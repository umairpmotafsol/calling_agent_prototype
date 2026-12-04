"""Accurate caller lines for the saved transcript.

The Realtime session's own caller transcription is unreliable for callers who mix English
and Urdu: in testing it wrote English like "two p.m." in Urdu script, while the same model
called directly, one sentence at a time, got every test sentence right. So during the call
this keeps the caller's audio, and when the call ends it transcribes each stretch of their
speech (from the session's speech detector) and returns the lines with their start times.

It only changes the saved transcript; what Ava hears and says is unaffected.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import wave
from typing import Any

from livekit import rtc
from livekit.agents import AgentSession, UserStateChangedEvent
from openai import AsyncOpenAI

logger = logging.getLogger("poc.caller_text")

RATE = 16000
MODEL = "gpt-4o-transcribe"
BEFORE_S = 0.5  # the speech detector reports speech a little after it starts
AFTER_S = 0.3
MIN_SPEECH_S = 0.3
JOIN_GAP_S = 0.8  # pauses shorter than this are inside one sentence
MAX_PARALLEL = 4


class CallerAudio:
    def __init__(self, hint: str | None) -> None:
        self._hint = hint
        self._chunks: list[tuple[float, bytes]] = []  # (time the chunk ended, 16-bit mono PCM)
        self._speech: list[list[float | None]] = []  # [start, end] of each stretch of caller speech
        self._task: asyncio.Task[None] | None = None
        self.usage: dict[str, Any] | None = None

    # ---------------------------------------------------------------- during the call
    def attach(self, session: AgentSession) -> None:
        session.on("user_state_changed", self._on_user_state)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        at = ev.speech_timestamp or ev.created_at
        if ev.new_state == "speaking":
            self._speech.append([at, None])
        elif ev.old_state == "speaking" and self._speech and self._speech[-1][1] is None:
            self._speech[-1][1] = at

    def listen(self, room: rtc.Room, identity: str) -> None:
        """Keep the audio of `identity`'s microphone, now or once it is published."""

        def pick(track: rtc.Track, participant: rtc.RemoteParticipant) -> None:
            if self._task is None and participant.identity == identity and track.kind == rtc.TrackKind.KIND_AUDIO:
                self._task = asyncio.create_task(self._record(track))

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

    # ---------------------------------------------------------------- after the call
    async def lines(self) -> list[dict[str, Any]] | None:
        """The caller's lines as [{"t", "text"}], or None if there was nothing to transcribe."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if not self._chunks or not self._speech:
            return None

        ended = self._chunks[-1][0]
        spans = [(s, e if e is not None else ended) for s, e in self._speech]
        # the detector splits on short pauses; a sentence cut in pieces transcribes worse
        merged: list[tuple[float, float]] = []
        for s, e in spans:
            if merged and s - merged[-1][1] < JOIN_GAP_S:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        spans = [(s, e) for s, e in merged if e - s >= MIN_SPEECH_S]

        client = AsyncOpenAI()
        gate = asyncio.Semaphore(MAX_PARALLEL)
        tokens_in = tokens_out = 0

        async def one(start: float, end: float) -> dict[str, Any] | None:
            nonlocal tokens_in, tokens_out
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
            async with gate:
                r = await asyncio.wait_for(client.audio.transcriptions.create(**kwargs), 30)
            usage = getattr(r, "usage", None)
            tokens_in += getattr(usage, "input_tokens", 0) or 0
            tokens_out += getattr(usage, "output_tokens", 0) or 0
            text = (r.text or "").strip()
            # on near-silence the model can repeat the hint back instead of transcribing
            if not text or (self._hint and len(text) >= 25 and text.rstrip(". ") in self._hint):
                return None
            return {"t": start, "text": text}

        results = await asyncio.gather(*(one(s, e) for s, e in spans), return_exceptions=True)
        failed = [r for r in results if isinstance(r, BaseException)]
        if failed:
            logger.warning("%d of %d caller lines could not be transcribed: %s", len(failed), len(spans), failed[0])
            if len(failed) == len(results):
                return None
        self.usage = {"type": "stt_usage", "model": MODEL, "label": "Transcript (after the call)",
                      "input_tokens": tokens_in, "output_tokens": tokens_out}
        return [r for r in results if isinstance(r, dict)]
