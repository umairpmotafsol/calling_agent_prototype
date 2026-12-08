"""Cloud Infotech voice POC: one LiveKit Agents worker for inbound and outbound calls
and for browser calls from the web demo, running on OpenAI Realtime. Replies are spoken by
OpenAI or ElevenLabs (VOICE_PROVIDER). The agent is Alex, the voice assistant for Anzovia Ai;
what Alex knows and says is in poc/prompts.py and knowledge/anzovia_ai.md.

  uv run agent.py console   # talk to it from your mic, no phone needed
  uv run agent.py dev       # take phone and web-demo calls through LiveKit

Inbound calls arrive through the SIP dispatch rule (scripts/setup_telephony.py).
Outbound calls are started with scripts/make_call.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

from livekit import api, rtc
from livekit.agents import NOT_GIVEN, Agent, AgentServer, AgentSession, JobContext, cli, inference, room_io
from livekit.agents.beta.tools import EndCallTool
from livekit.plugins import elevenlabs, openai
from openai.types.realtime import AudioTranscription, RealtimeReasoning
from openai.types.realtime.realtime_audio_input_turn_detection import SemanticVad, ServerVad

from poc import prompts, store
from poc.caller_text import CallerAudio
from poc.config import (
    AGENT_NAME,
    CALLER_LANGUAGES,
    ELEVEN_MODEL,
    ELEVEN_VOICE_ID,
    MAX_CALL_SECONDS,
    REALTIME_MODEL,
    REALTIME_VOICE,
    SPEECH_THRESHOLD,
    TRANSCRIBE_MODEL,
    TURN_SILENCE_MS,
    VOICE_LABEL,
    VOICE_PROVIDER,
)
from poc.telemetry import CallRecorder

logger = logging.getLogger("poc.agent")
server = AgentServer()

JOIN_TIMEOUT_SECONDS = 20


# ---------------------------------------------------------------- session
def turn_detection() -> SemanticVad | ServerVad:
    if TURN_SILENCE_MS:
        return ServerVad(type="server_vad", silence_duration_ms=TURN_SILENCE_MS,
                         threshold=SPEECH_THRESHOLD, create_response=True, interrupt_response=True)
    return SemanticVad(type="semantic_vad", eagerness="high", create_response=True, interrupt_response=True)


def transcription() -> AudioTranscription:
    # No fixed language, so any language is transcribed. Newer models take a list of expected
    # languages; older ones take a text hint. These live caller lines are replaced in the
    # saved transcript by poc/caller_text.py, which is more accurate for mixed English/Urdu.
    if not CALLER_LANGUAGES:
        return AudioTranscription(model=TRANSCRIBE_MODEL)
    if TRANSCRIBE_MODEL in ("gpt-transcribe", "gpt-live-transcribe"):
        return AudioTranscription(model=TRANSCRIBE_MODEL, languages=CALLER_LANGUAGES)
    return AudioTranscription(model=TRANSCRIBE_MODEL, prompt=prompts.transcription_hint(CALLER_LANGUAGES))


def build_session(*, phone: bool) -> AgentSession:
    return AgentSession(
        # OpenAI decides when the caller has finished. This local detector only timestamps
        # when they actually went quiet, so measured latency includes the end-of-turn wait.
        vad=inference.VAD(),
        llm=openai.realtime.RealtimeModel(
            model=REALTIME_MODEL,
            voice=REALTIME_VOICE,
            modalities=["text"] if VOICE_PROVIDER == "elevenlabs" else ["audio"],
            # only the gpt-realtime-2 family reasons; gpt-realtime rejects the option, and with
            # it the rest of the session settings (transcription, turn detection, noise reduction)
            reasoning=RealtimeReasoning(effort="minimal") if REALTIME_MODEL.startswith("gpt-realtime-2")
            else NOT_GIVEN,
            input_audio_transcription=transcription(),
            input_audio_noise_reduction="near_field" if phone else "far_field",
            turn_detection=turn_detection(),
        ),
        tts=elevenlabs.TTS(voice_id=ELEVEN_VOICE_ID, model=ELEVEN_MODEL)
        if VOICE_PROVIDER == "elevenlabs" else NOT_GIVEN,
    )


async def _enforce_time_limit(ctx: JobContext) -> None:
    await asyncio.sleep(MAX_CALL_SECONDS)
    logger.info("time limit of %ss reached, ending call", MAX_CALL_SECONDS)
    try:
        await ctx.delete_room()
    finally:
        ctx.shutdown("time limit")


async def _greet(session: AgentSession, instructions: str) -> None:
    # The caller's audio is switched off (set_audio_enabled(False) before session.start) until
    # the greeting finishes, so background noise can't cut off the AI and recording notice.
    # allow_interruptions=False does not work here: OpenAI's own turn detection ignores it.
    try:
        await session.generate_reply(instructions=instructions)
    finally:
        session.input.set_audio_enabled(True)


def room_options(identity: str | None) -> room_io.RoomOptions:
    if identity:
        return room_io.RoomOptions(participant_identity=identity, delete_room_on_close=True)
    return room_io.RoomOptions(delete_room_on_close=True)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    meta: dict[str, Any] = json.loads(ctx.job.metadata or "{}")
    phone = meta.get("phone_number")

    recorder = CallRecorder(
        call_id=ctx.room.name,
        direction="outbound" if phone else "inbound",
        model=REALTIME_MODEL,
        settings={"turn_silence_ms": TURN_SILENCE_MS, "speech_threshold": SPEECH_THRESHOLD,
                  "voice": VOICE_LABEL, "languages": CALLER_LANGUAGES},
    )
    session = build_session(phone=ctx.room.name.startswith(("call-", "out-")))
    recorder.attach(session)
    caller_audio = CallerAudio(prompts.transcription_hint(CALLER_LANGUAGES))
    caller_audio.attach(session)

    limit = None if ctx.is_fake_job() else asyncio.create_task(_enforce_time_limit(ctx))

    async def _finalize() -> None:
        if limit:
            limit.cancel()
        if recorder.answered_at is None and "dial_error" not in recorder.events:
            return  # nobody joined, so there is no call to record
        caller_lines = None
        try:
            caller_lines = await asyncio.wait_for(caller_audio.lines(), 40)
        except Exception:  # keep the Realtime session's caller lines instead
            logger.exception("could not transcribe the caller's audio after the call")
        record = recorder.finalize(session, caller_lines, caller_audio.usage)
        if store.database_url() and recorder.direction != "console":
            try:
                await asyncio.to_thread(store.save, record)
            except Exception:
                logger.exception("could not save call to the database")

    ctx.add_shutdown_callback(_finalize)
    await ctx.connect()

    if phone:
        await _outbound(ctx, session, recorder, caller_audio, meta)
    else:
        await _inbound(ctx, session, recorder, caller_audio)


async def _inbound(
    ctx: JobContext, session: AgentSession, recorder: CallRecorder, caller_audio: CallerAudio
) -> None:
    identity = None
    recorder.direction = "console"
    if not ctx.is_fake_job():  # console mode has no remote participant
        try:
            participant = await asyncio.wait_for(ctx.wait_for_participant(), JOIN_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:  # they left before the agent joined
            logger.info("no caller joined, leaving")
            ctx.shutdown("no caller")
            return
        identity = participant.identity
        if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            recorder.direction = "inbound"
            recorder.events["caller_number"] = participant.attributes.get("sip.phoneNumber")
        else:
            recorder.direction = "web"
        caller_audio.listen(ctx.room, identity)
    recorder.answered_at = time.time()

    agent = Agent(instructions=prompts.inbound_prompt(CALLER_LANGUAGES),
                  tools=[EndCallTool(ignore_on_enter=True)])
    session.input.set_audio_enabled(False)  # until the greeting is done, see _greet
    await session.start(agent=agent, room=ctx.room, room_options=room_options(identity))
    await _greet(session, prompts.INBOUND_GREETING)


async def _outbound(
    ctx: JobContext, session: AgentSession, recorder: CallRecorder, caller_audio: CallerAudio,
    meta: dict[str, Any],
) -> None:
    phone = meta["phone_number"]
    identity = f"callee-{phone.lstrip('+')}"
    trunk_id = os.getenv("LIVEKIT_SIP_OUTBOUND_TRUNK_ID", "").strip()
    if not trunk_id:
        raise RuntimeError("LIVEKIT_SIP_OUTBOUND_TRUNK_ID is not set (run scripts/setup_telephony.py)")

    # what the call is about: one of the test campaigns' opening scripts, or a custom reason
    name = str(meta.get("name") or "")
    campaign = meta.get("campaign") if meta.get("campaign") in prompts.CAMPAIGNS else prompts.DEFAULT_CAMPAIGN
    industry = str(meta.get("industry") or "")
    reason = str(meta.get("reason") or "")
    recorder.events["campaign"] = "custom" if reason else campaign
    agent = Agent(
        instructions=prompts.outbound_prompt(name, CALLER_LANGUAGES, campaign=campaign,
                                             industry=industry, reason=reason),
        tools=[EndCallTool(ignore_on_enter=True)],
    )
    session.input.set_audio_enabled(False)  # until the greeting is done, see _greet
    await session.start(agent=agent, room=ctx.room, room_options=room_options(identity))
    caller_audio.listen(ctx.room, identity)

    dial_started = time.time()
    try:
        await ctx.api.sip.create_sip_participant(
            api.CreateSIPParticipantRequest(
                room_name=ctx.room.name,
                sip_trunk_id=trunk_id,
                sip_call_to=phone,
                sip_number=os.getenv("TWILIO_PHONE_NUMBER") or None,
                participant_identity=identity,
                participant_name=meta.get("name") or "Callee",
                wait_until_answered=True,
            )
        )
    except api.TwirpError as e:  # no answer, busy, rejected number, trunk auth failure ...
        md = e.metadata or {}
        recorder.events["dial_error"] = {
            "message": e.message,
            "sip_status_code": md.get("sip_status_code"),
            "sip_status": md.get("sip_status"),
        }
        logger.error("outbound call to %s failed: %s", phone, recorder.events["dial_error"])
        ctx.shutdown("dial failed")
        return

    recorder.answered_at = time.time()
    recorder.events["ring_time_s"] = round(recorder.answered_at - dial_started, 2)
    await _greet(session, prompts.outbound_greeting(name, campaign, industry, reason))


if __name__ == "__main__":
    cli.run_app(server)
