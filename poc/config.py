"""Paths and settings shared by the agent and the scripts. Values come from .env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
load_dotenv(ROOT / ".env")

# Name the worker registers under; the SIP dispatch rule and make_call.py target it.
AGENT_NAME = (os.getenv("AGENT_NAME") or "ci-voice-agent").strip()

REALTIME_MODEL = os.getenv("REALTIME_MODEL", "gpt-realtime-2.1-mini").strip()
REALTIME_VOICE = os.getenv("REALTIME_VOICE", "marin").strip()

# Who speaks the reply: "openai" (the realtime model itself) or "elevenlabs" (the realtime
# model writes the reply as text and ElevenLabs speaks it).
VOICE_PROVIDER = (os.getenv("VOICE_PROVIDER") or "openai").strip().lower()
if VOICE_PROVIDER not in ("openai", "elevenlabs"):
    raise ValueError(f"VOICE_PROVIDER must be openai or elevenlabs, not {VOICE_PROVIDER!r}")
ELEVEN_MODEL = (os.getenv("ELEVEN_MODEL") or "eleven_flash_v2_5").strip()
ELEVEN_VOICE_ID = os.getenv("ELEVEN_VOICE_ID", "").strip()
if VOICE_PROVIDER == "elevenlabs" and not ELEVEN_VOICE_ID:
    raise ValueError("ELEVEN_VOICE_ID is needed when VOICE_PROVIDER=elevenlabs")
# Shown on the results, where calls are grouped by it.
VOICE_LABEL = f"ElevenLabs {ELEVEN_MODEL}" if VOICE_PROVIDER == "elevenlabs" else f"OpenAI {REALTIME_VOICE}"

# Languages callers are expected to speak, as ISO-639-1 codes (e.g. "en,ur"). The agent always
# replies in the caller's language; this list makes transcription and Urdu/Hindi handling
# more accurate. Empty = any language.
CALLER_LANGUAGES = [x.strip().lower() for x in os.getenv("CALLER_LANGUAGES", "").split(",") if x.strip()]
# Transcribes the caller, once per sentence, for the live web page and the saved transcript
# (poc/caller_text.py); the model hears the audio itself. gpt-4o-transcribe: in testing, the
# mini model wrote Urdu in Hindi script.
TRANSCRIBE_MODEL = (os.getenv("TRANSCRIBE_MODEL") or "gpt-4o-transcribe").strip()

# How OpenAI decides the caller has finished. 0 = semantic (judges the sentence);
# a number = reply after that many milliseconds of silence.
TURN_SILENCE_MS = int(os.getenv("TURN_SILENCE_MS") or 0)
# With TURN_SILENCE_MS set: how loud sound must be to count as the caller speaking (0 to 1,
# OpenAI's default is 0.5). Higher ignores more background noise but can miss quiet callers.
SPEECH_THRESHOLD = float(os.getenv("SPEECH_THRESHOLD") or 0.5)
if not 0 < SPEECH_THRESHOLD < 1:
    raise ValueError("SPEECH_THRESHOLD must be between 0 and 1")

# Krisp voice isolation on the caller's audio: removes other people talking nearby and
# background noise before OpenAI hears it. Billed per minute by LiveKit Cloud.
# KRISP_LEVEL is how strongly it suppresses (0 to 100, Krisp's default is 75); 0 = off.
KRISP_LEVEL = int(os.getenv("KRISP_LEVEL") or 75)
if not 0 <= KRISP_LEVEL <= 100:
    raise ValueError("KRISP_LEVEL must be between 0 and 100")

# Hard limit on call length, enforced by the agent.
MAX_CALL_SECONDS = int(os.getenv("MAX_CALL_SECONDS") or 300)
