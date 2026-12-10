"""Accurate caller lines, live on the web page and in the saved transcript.

This is the only transcription of the caller (the Realtime session's own is off). In testing
the session's version wrote English like "two p.m." in Urdu script and dropped words for
callers who mix English and Urdu, while the same model called directly, one sentence at a
time, got every test sentence right. So this keeps the caller's audio and, each time they
finish a sentence (judged by the session's speech detector), transcribes it directly and:
  - sends it to the room on the `caller.text` topic as {"id", "k", "text"}, where k is how
    many replies the agent had started before it, so the web page can put it in the right place;
  - keeps it for the saved transcript (lines(), at the end of the call).

It only changes the transcripts; what the agent hears and says is unaffected.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
import wave
from typing import Any

from livekit import rtc
from livekit.agents import AgentSession, AgentStateChangedEvent, UserStateChangedEvent
from openai import AsyncOpenAI

from poc.config import TRANSCRIBE_MODEL

logger = logging.getLogger("poc.caller_text")

TOPIC = "caller.text"
RATE = 16000
MODEL = TRANSCRIBE_MODEL
BEFORE_S = 0.5  # the speech detector reports speech a little after it starts
AFTER_S = 0.3
MIN_SPEECH_S = 0.3
JOIN_GAP_S = 0.8  # pauses shorter than this are inside one sentence
MAX_PARALLEL = 4


class CallerAudio:
    def __init__(self, hint: str | None) -> None:
        self._hint = hint
        self._room: rtc.Room | None = None
        self._chunks: list[tuple[float, bytes]] = []  # (time the chunk ended, 16-bit mono PCM)
        self._speech: list[list[float | None]] = []  # [start, end] of each stretch of caller speech
        self._agent_starts: list[float] = []  # when each of the agent's replies started
        self._record_task: asyncio.Task[None] | None = None
        self._settle_task: asyncio.Task[None] | None = None
        self._sentences: dict[float, asyncio.Task[str | None]] = {}  # by sentence start
        self._client: AsyncOpenAI | None = None
        self._gate = asyncio.Semaphore(MAX_PARALLEL)
        self._tokens_in = self._tokens_out = 0
        self.usage: dict[str, Any] | None = None

    # ---------------------------------------------------------------- during the call
    def attach(self, session: AgentSession) -> None:
        session.on("user_state_changed", self._on_user_state)
        session.on("agent_state_changed", self._on_agent_state)

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        if ev.new_state == "speaking":
            self._agent_starts.append(ev.created_at)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        at = ev.speech_timestamp or ev.created_at
        if ev.new_state == "speaking":
            self._speech.append([at, None])
            if self._settle_task:  # they carried on, so the sentence isn't finished
                self._settle_task.cancel()
        elif ev.old_state == "speaking" and self._speech and self._speech[-1][1] is None:
            self._speech[-1][1] = at
            self._settle_task = asyncio.create_task(self._settle())

    async def _settle(self) -> None:
        await asyncio.sleep(JOIN_GAP_S)
        sentences = self._sentence_spans(time.time())
        if sentences:
            start, end = sentences[-1]
            if start not in self._sentences:
                self._sentences[start] = asyncio.create_task(self._live(start, end))

    async def _live(self, start: float, end: float) -> str | None:
        text = await self._transcribe(start, end)
        if text and self._room is not None and self._room.isconnected():
            k = sum(1 for t in self._agent_starts if t < start)
            try:
                await self._room.local_participant.send_text(
                    json.dumps({"id": f"{start:.3f}", "k": k, "text": text}, ensure_ascii=False), topic=TOPIC)
            except Exception:
                logger.warning("could not send the caller's line to the room", exc_info=True)
        return text

    def listen(self, room: rtc.Room, identity: str) -> None:
        """Keep the audio of `identity`'s microphone, now or once it is published."""
        self._room = room

        def pick(track: rtc.Track, participant: rtc.RemoteParticipant) -> None:
            if (self._record_task is None and participant.identity == identity
                    and track.kind == rtc.TrackKind.KIND_AUDIO):
                self._record_task = asyncio.create_task(self._record(track))

        for p in room.remote_participants.values():
            for pub in p.track_publications.values():
                if pub.track is not None:
                    pick(pub.track, p)
        room.on("track_subscribed", lambda track, _pub, participant: pick(track, participant))

    async def _record(self, track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=RATE, num_channels=1)
        try:
            async for ev in stream:
                self._chunks.append((time.time(), bytes(ev.frame.data)))
        finally:
            await stream.aclose()

    # ---------------------------------------------------------------- shared
    def _sentence_spans(self, now: float) -> list[tuple[float, float]]:
        """Finished stretches of speech, joined across short pauses into sentences."""
        merged: list[tuple[float, float]] = []
        for s, e in self._speech:
            e = e if e is not None else now
            if merged and s - merged[-1][1] < JOIN_GAP_S:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        return [(s, e) for s, e in merged if e - s >= MIN_SPEECH_S]

    async def _transcribe(self, start: float, end: float) -> str | None:
        pcm = b"".join(c for t, c in self._chunks if start - BEFORE_S <= t <= end + AFTER_S)
        if not pcm:
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        kwargs: dict[str, Any] = {"model": MODEL, "file": ("speech.wav", buf.getvalue())}
        if self._hint:
            kwargs["prompt"] = self._hint
        self._client = self._client or AsyncOpenAI()
        async with self._gate:
            r = await asyncio.wait_for(self._client.audio.transcriptions.create(**kwargs), 30)
        usage = getattr(r, "usage", None)
        self._tokens_in += getattr(usage, "input_tokens", 0) or 0
        self._tokens_out += getattr(usage, "output_tokens", 0) or 0
        text = (r.text or "").strip()
        # on near-silence the model can repeat the hint back instead of transcribing
        if not text or (self._hint and len(text) >= 25 and text.rstrip(". ") in self._hint):
            return None
        return text

    # ---------------------------------------------------------------- after the call
    async def lines(self) -> list[dict[str, Any]] | None:
        """The caller's lines as [{"t", "text"}], or None if there was nothing to transcribe."""
        for task in (self._record_task, self._settle_task):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        if not self._chunks or not self._speech:
            return None

        spans = self._sentence_spans(self._chunks[-1][0])
        # sentences already done live are reused; the rest (e.g. the last one) are done now
        tasks = [self._sentences.get(s) or asyncio.create_task(self._transcribe(s, e)) for s, e in spans]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            if self._client is not None:  # else it is closed after the job's event loop, which logs errors
                await self._client.close()
                self._client = None
        failed = [r for r in results if isinstance(r, BaseException)]
        if failed:
            logger.warning("%d of %d caller lines could not be transcribed: %s", len(failed), len(spans), failed[0])
            if len(failed) == len(results):
                return None
        self.usage = {"type": "stt_usage", "model": MODEL, "label": "Caller lines (direct)",
                      "input_tokens": self._tokens_in, "output_tokens": self._tokens_out}
        return [{"t": s, "text": r} for (s, _), r in zip(spans, results) if isinstance(r, str)]
