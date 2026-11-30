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
    UserStateChangedEvent,
)
from livekit.agents.llm import ChatMessage

from .config import RUNS_DIR
from .pricing import estimate_cost

logger = logging.getLogger("poc.telemetry")

TURN_FIELDS = ["call_id", "direction", "turn", "e2e_sdk_ms", "e2e_state_ms",
               "llm_ttft_ms", "user_text", "agent_text"]


def _ms(v: float | None) -> float | None:
    return None if v is None else round(v * 1000, 1)


@dataclass
class CallRecorder:
    call_id: str
    direction: str
    model: str
    started_at: float = field(default_factory=time.time)
    answered_at: float | None = None
    turns: list[dict[str, Any]] = field(default_factory=list)
    usage: list[dict[str, Any]] = field(default_factory=list)
    events: dict[str, Any] = field(default_factory=dict)

    _user_stopped_at: float | None = None
    _state_latency: float | None = None
    _last_user_text: str = ""

    def attach(self, session: AgentSession) -> None:
        session.on("user_state_changed", self._on_user_state)
        session.on("agent_state_changed", self._on_agent_state)
        session.on("conversation_item_added", self._on_item)
        session.on("session_usage_updated", self._on_usage)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.old_state == "speaking" and ev.new_state == "listening":
            self._user_stopped_at = ev.speech_timestamp or ev.created_at

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        if ev.new_state == "speaking" and self._user_stopped_at is not None:
            self._state_latency = ev.created_at - self._user_stopped_at
            self._user_stopped_at = None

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
            "llm_ttft_ms": _ms(m.get("llm_node_ttft")),
            "user_text": self._last_user_text,
            "agent_text": item.text_content or "",
        }
        self._state_latency = None
        self._last_user_text = ""
        self.turns.append(turn)
        logger.info("turn %d  e2e_sdk=%sms e2e_state=%sms", turn["turn"],
                    turn["e2e_sdk_ms"], turn["e2e_state_ms"])

    def _on_usage(self, ev: SessionUsageUpdatedEvent) -> None:
        # cumulative totals per model; keep the latest snapshot
        self.usage = [u.model_dump() for u in ev.usage.model_usage]

    def finalize(self, session: AgentSession | None = None) -> dict[str, Any]:
        ended_at = time.time()
        if session is not None:
            try:
                self.usage = [u.model_dump() for u in session.usage.model_usage]
            except Exception:  # session already torn down; keep the last snapshot
                pass

        # billable telephony time starts when the call connects
        connected_at = self.answered_at or self.started_at
        duration = max(ended_at - connected_at, 0.0)
        cost = estimate_cost(usage=self.usage, duration_s=duration, direction=self.direction)
        record = {
            "call_id": self.call_id,
            "direction": self.direction,
            "model": self.model,
            "started_at": self.started_at,
            "connected_at": connected_at,
            "ended_at": ended_at,
            "duration_s": round(duration, 2),
            "turns": self.turns,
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
