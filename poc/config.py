"""Paths and settings shared by the agent and the scripts. Values come from .env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
load_dotenv(ROOT / ".env")

# Name the worker registers under; the SIP dispatch rule and make_call.py target it.
AGENT_NAME = "ci-voice-agent"

REALTIME_MODEL = os.getenv("REALTIME_MODEL", "gpt-realtime-2.1-mini").strip()
REALTIME_VOICE = os.getenv("REALTIME_VOICE", "marin").strip()

# How OpenAI decides the caller has finished. 0 = semantic (judges the sentence);
# a number = reply after that many milliseconds of silence.
TURN_SILENCE_MS = int(os.getenv("TURN_SILENCE_MS") or 0)

# Hard limit on call length, enforced by the agent.
MAX_CALL_SECONDS = int(os.getenv("MAX_CALL_SECONDS") or 300)
