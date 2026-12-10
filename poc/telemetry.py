"""Per-call latency and usage recording.

Every call appends one JSON line to runs/calls.jsonl and one row per agent turn to
runs/turns.csv. scripts/report.py turns them into the POC benchmark.

Turn latency (caller stops speaking -> agent starts speaking) is captured two ways so
the numbers can be cross-checked:
  e2e_sdk   : LiveKit's own per-turn `e2e_latency`, from ChatMessage.metrics
  e2e_state : the same interval measured from user/agent state-change events
Both start at the local speech detector's end-of-speech time, so they include the wait
for OpenAI to decide the turn is over. Neither includes network or PSTN/SIP transport.
"""

from __future__ import annotations

import csv
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from livekit.agents import (
    AgentSession,
    AgentStateChangedEvent,
    ConversationItemAddedEvent,
    SessionUsageUpdatedEvent,
    SpeechCreatedEvent,
    UserStateChangedEvent,
)
from livekit.agents.llm import ChatMessage

from .config import RUNS_DIR
from .pricing import estimate_cost

logger = logging.getLogger("poc.telemetry")

TURN_FIELDS = ["call_id", "direction", "turn", "e2e_sdk_ms", "e2e_state_ms",
               "end_of_turn_ms", "response_ms", "user_text", "agent_text"]


def transcript(session: AgentSession | None,
               caller_lines: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """What the caller and the agent said, in order, from the session's history.

    Unlike the per-turn text, this keeps every caller message, including several in a
    row. With `caller_lines` (poc/caller_text.py: [{"t", "text"}], transcribed after the
    call) those replace the Realtime session's less accurate caller lines, placed by time.
    """
    if session is None:
        return []
    try:
        items = list(session.history.items)
    except Exception:  # never lose the call's measurements over the transcript
        logger.exception("could not read the call transcript")
        return []
    timed: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        if not isinstance(item, ChatMessage) or item.role not in ("user", "assistant"):
            continue
        if item.role == "user" and caller_lines is not None:
            continue
        text = (item.text_content or "").strip()
        if text:
            line = {"who": "caller" if item.role == "user" else "agent", "text": text}
            if item.interrupted:
                line["interrupted"] = True
            timed.append((item.created_at, line))
    for c in caller_lines or []:
        timed.append((c["t"], {"who": "caller", "text": c["text"]}))
    timed.sort(key=lambda x: x[0])  # stable, so history order holds for equal times
    return [line for _, line in timed]


def _ms(v: float | None) -> float | None:
    return None if v is None else round(v * 1000, 1)


@dataclass
class CallRecorder:
    call_id: str
    direction: str
    model: str
    settings: dict[str, Any] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)
    answered_at: float | None = None
    turns: list[dict[str, Any]] = field(default_factory=list)
    usage: list[dict[str, Any]] = field(default_factory=list)
    events: dict[str, Any] = field(default_factory=dict)

    _user_stopped_at: float | None = None
    _turn_decided_at: float | None = None
    _state_latency: float | None = None
    _end_of_turn: float | None = None
    _last_user_text: str = ""

    def attach(self, session: AgentSession) -> None:
        session.on("user_state_changed", self._on_user_state)
        session.on("agent_state_changed", self._on_agent_state)
        session.on("speech_created", self._on_speech_created)
        session.on("conversation_item_added", self._on_item)
        session.on("session_usage_updated", self._on_usage)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.old_state == "speaking" and ev.new_state == "listening":
            self._user_stopped_at = ev.speech_timestamp or ev.created_at

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        if ev.new_state == "speaking" and self._user_stopped_at is not None:
            self._state_latency = ev.created_at - self._user_stopped_at
            if self._turn_decided_at and self._user_stopped_at <= self._turn_decided_at <= ev.created_at:
                self._end_of_turn = self._turn_decided_at - self._user_stopped_at
            self._user_stopped_at = self._turn_decided_at = None

    def _on_speech_created(self, ev: SpeechCreatedEvent) -> None:
        # OpenAI starts a reply the moment it decides the caller has finished (replies the
        # agent asks for itself, like the greeting, are user_initiated)
        if not ev.user_initiated:
            self._turn_decided_at = ev.created_at

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, ChatMessage):
            return
        if item.role == "user":
            self._last_user_text = item.text_content or ""
            return
        if item.role != "assistant":
            return

        m = item.metrics or {}
        turn = {
            "turn": len(self.turns) + 1,
            "e2e_sdk_ms": _ms(m.get("e2e_latency")),
            "e2e_state_ms": _ms(self._state_latency),
            "end_of_turn_ms": _ms(self._end_of_turn),  # waiting for OpenAI to decide the turn is over
            "response_ms": _ms(self._state_latency - self._end_of_turn)  # from that decision to first audio
            if self._state_latency is not None and self._end_of_turn is not None else None,
            "user_text": self._last_user_text,
            "agent_text": item.text_content or "",
        }
        self._state_latency = self._end_of_turn = None
        self._last_user_text = ""
        self.turns.append(turn)
        logger.info("turn %d  e2e_sdk=%sms e2e_state=%sms end_of_turn=%sms response=%sms", turn["turn"],
                    turn["e2e_sdk_ms"], turn["e2e_state_ms"], turn["end_of_turn_ms"], turn["response_ms"])

    def _on_usage(self, ev: SessionUsageUpdatedEvent) -> None:
        # cumulative totals per model; keep the latest snapshot
        self.usage = [u.model_dump() for u in ev.usage.model_usage]

    def finalize(self, session: AgentSession | None = None,
                 caller_lines: list[dict[str, Any]] | None = None,
                 extra_usage: dict[str, Any] | None = None) -> dict[str, Any]:
        ended_at = time.time()
        if session is not None:
            try:
                self.usage = [u.model_dump() for u in session.usage.model_usage]
            except Exception:  # session already torn down; keep the last snapshot
                pass
        if extra_usage:
            self.usage = [*self.usage, extra_usage]

        # billable time starts when the call connects; a call that never did has none
        connected_at = self.answered_at or ended_at
        duration = max(ended_at - connected_at, 0.0)
        cost = estimate_cost(usage=self.usage, duration_s=duration, direction=self.direction)
        record = {
            "call_id": self.call_id,
            "direction": self.direction,
            "model": self.model,
            "settings": self.settings,
            "started_at": self.started_at,
            "connected_at": connected_at,
            "ended_at": ended_at,
            "duration_s": round(duration, 2),
            "turns": self.turns,
            "transcript": transcript(session, caller_lines),
            "usage": self.usage,
            "cost": cost,
            "events": self.events,
        }
        try:
            self._write(record)
        except OSError:  # e.g. read-only filesystem when hosted
            logger.exception("could not save call record")
        logger.info("call %s done: %.1fs, %d turns, est. $%.4f/min",
                    self.call_id, duration, len(self.turns), cost["per_minute_usd"])
        return record

    def _write(self, record: dict[str, Any]) -> None:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        with open(RUNS_DIR / "calls.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

        turns_path = RUNS_DIR / "turns.csv"
        new_file = not turns_path.exists()
        with open(turns_path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=TURN_FIELDS)
            if new_file:
                w.writeheader()
            for t in self.turns:
                w.writerow({"call_id": self.call_id, "direction": self.direction, **t})
