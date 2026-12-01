"""Cloud Infotech voice POC: one LiveKit Agents worker for inbound and outbound calls
and for browser calls from the web demo, running on OpenAI Realtime. Replies are spoken by
OpenAI or ElevenLabs (VOICE_PROVIDER).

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

from poc import store
from poc.config import (
    AGENT_NAME,
    ELEVEN_MODEL,
    ELEVEN_VOICE_ID,
    MAX_CALL_SECONDS,
    REALTIME_MODEL,
    REALTIME_VOICE,
    TURN_SILENCE_MS,
    VOICE_LABEL,
    VOICE_PROVIDER,
)
from poc.telemetry import CallRecorder

logger = logging.getLogger("poc.agent")
server = AgentServer()

JOIN_TIMEOUT_SECONDS = 20

# ---------------------------------------------------------------- prompts
# A demo business so the calls are realistic. In the platform this comes from the
# tenant's business profile.
BUSINESS = """\
You are Ava, the phone assistant for Bright Smile Dental, a dental clinic.
Opening hours: Monday, Tuesday and Thursday 8 am to 6 pm; Wednesday 8 am to 7 pm; Friday 8 am
to 3 pm; closed on weekends.
Services: check-up and cleaning 120 dollars, teeth whitening 350 dollars, fillings from
150 dollars, same-day emergency visits when possible.
Insurance: most major PPO plans are accepted. Parking: free lot behind the building.
"""

STYLE = """\
This is a phone call. Keep each reply to one or two short sentences in plain spoken
English, with no lists, symbols or formatting. Never invent facts that are not above:
if you don't know, offer to have a team member call back. If asked about a service that is
not listed, say you're not sure; never say it is or isn't offered. If the caller wants to book,
take their name and preferred day and time, and say the front desk will confirm by text.
You cannot see the calendar, so never say a time works or is available.
Greet and introduce yourself only once, at the start of the call; never repeat it. Answer
directly, without filler such as "let me think". If you only hear noise or something
unclear, ask the caller to repeat.
When the conversation is finished, say goodbye and end the call.
"""

INBOUND_PROMPT = BUSINESS + "\nYou are answering an incoming call.\n" + STYLE
INBOUND_GREETING = (
    "Say exactly this, once, then stop and wait for the caller to speak: \"Hi, this is Ava from "
    "Bright Smile Dental. I'm an AI assistant and this call may be recorded. How can I help?\""
)


def outbound_prompt(name: str, reason: str) -> str:
    return (
        BUSINESS
        + f"\nYou are calling {name or 'a patient'} about: {reason}.\n"
        "When they answer, greet them by name, say you're an AI assistant calling from "
        "Bright Smile Dental, and give the reason for the call in one sentence. "
        "If they ask not to be called again, apologise, confirm it, and end the call.\n"
        + STYLE
    )


# ---------------------------------------------------------------- session
def turn_detection() -> SemanticVad | ServerVad:
    if TURN_SILENCE_MS:
        return ServerVad(type="server_vad", silence_duration_ms=TURN_SILENCE_MS,
                         create_response=True, interrupt_response=True)
    return SemanticVad(type="semantic_vad", eagerness="high", create_response=True, interrupt_response=True)


def build_session(*, phone: bool) -> AgentSession:
    return AgentSession(
        # OpenAI decides when the caller has finished. This local detector only timestamps
        # when they actually went quiet, so measured latency includes the end-of-turn wait.
        vad=inference.VAD(),
        llm=openai.realtime.RealtimeModel(
            model=REALTIME_MODEL,
            voice=REALTIME_VOICE,
            modalities=["text"] if VOICE_PROVIDER == "elevenlabs" else ["audio"],
            reasoning=RealtimeReasoning(effort="minimal"),
            input_audio_transcription=AudioTranscription(model="gpt-4o-mini-transcribe", language="en"),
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
        settings={"turn_silence_ms": TURN_SILENCE_MS, "voice": VOICE_LABEL},
    )
    session = build_session(phone=ctx.room.name.startswith(("call-", "out-")))
    recorder.attach(session)

    limit = None if ctx.is_fake_job() else asyncio.create_task(_enforce_time_limit(ctx))

    async def _finalize() -> None:
        if limit:
            limit.cancel()
        if recorder.answered_at is None and "dial_error" not in recorder.events:
            return  # nobody joined, so there is no call to record
        record = recorder.finalize(session)
        if store.database_url() and recorder.direction != "console":
            try:
                await asyncio.to_thread(store.save, record)
            except Exception:
                logger.exception("could not save call to the database")

    ctx.add_shutdown_callback(_finalize)
    await ctx.connect()

    if phone:
        await _outbound(ctx, session, recorder, meta)
    else:
        await _inbound(ctx, session, recorder)


async def _inbound(ctx: JobContext, session: AgentSession, recorder: CallRecorder) -> None:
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
    recorder.answered_at = time.time()

    agent = Agent(instructions=INBOUND_PROMPT, tools=[EndCallTool(ignore_on_enter=True)])
    await session.start(agent=agent, room=ctx.room, room_options=room_options(identity))
    session.generate_reply(instructions=INBOUND_GREETING)


async def _outbound(
    ctx: JobContext, session: AgentSession, recorder: CallRecorder, meta: dict[str, Any]
) -> None:
    phone = meta["phone_number"]
    identity = f"callee-{phone.lstrip('+')}"
    trunk_id = os.getenv("LIVEKIT_SIP_OUTBOUND_TRUNK_ID", "").strip()
    if not trunk_id:
        raise RuntimeError("LIVEKIT_SIP_OUTBOUND_TRUNK_ID is not set (run scripts/setup_telephony.py)")

    reason = meta.get("reason") or "a reminder about their upcoming appointment"
    agent = Agent(
        instructions=outbound_prompt(meta.get("name", ""), reason),
        tools=[EndCallTool(ignore_on_enter=True)],
    )
    await session.start(agent=agent, room=ctx.room, room_options=room_options(identity))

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
    session.generate_reply(instructions="They just answered. Greet them as instructed.")


if __name__ == "__main__":
    cli.run_app(server)
