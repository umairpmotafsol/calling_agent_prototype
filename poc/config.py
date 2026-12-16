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

# Who speaks the reply: "openai" (the realtime model itself), or "elevenlabs" / "cartesia"
# (the realtime model writes the reply as text and that service speaks it). Switching is
# only this setting; each service keeps its own settings below.
VOICE_PROVIDER = (os.getenv("VOICE_PROVIDER") or "openai").strip().lower()
if VOICE_PROVIDER not in ("openai", "elevenlabs", "cartesia"):
    raise ValueError(f"VOICE_PROVIDER must be openai, elevenlabs or cartesia, not {VOICE_PROVIDER!r}")
ELEVEN_MODEL = (os.getenv("ELEVEN_MODEL") or "eleven_flash_v2_5").strip()
ELEVEN_VOICE_ID = os.getenv("ELEVEN_VOICE_ID", "").strip()
if VOICE_PROVIDER == "elevenlabs" and not ELEVEN_VOICE_ID:
    raise ValueError("ELEVEN_VOICE_ID is needed when VOICE_PROVIDER=elevenlabs")
# Cartesia runs through LiveKit Inference (LiveKit keys, billed by LiveKit) unless
# CARTESIA_API_KEY is set, in which case it uses your own Cartesia account and its voices.
CARTESIA_OWN_ACCOUNT = bool(os.getenv("CARTESIA_API_KEY", "").strip())
# Sonic 3.6 or later: Sonic 3 garbles Urdu when no language is set (tested 2026-12-16).
CARTESIA_MODEL = (os.getenv("CARTESIA_MODEL") or ("sonic-3.6" if CARTESIA_OWN_ACCOUNT else "cartesia/sonic-3.6")).strip()
CARTESIA_VOICE = (os.getenv("CARTESIA_VOICE") or "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc").strip()  # Jacqueline
# GPT-Live (REALTIME_MODEL=gpt-live-1.1): OpenAI's full-duplex voice model. It speaks with its
# own voice (REALTIME_VOICE; VOICE_PROVIDER is ignored) and decides itself when the caller has
# finished (TURN_SILENCE_MS and SPEECH_THRESHOLD are ignored). Alex answers from the voice
# model's own instructions; the backend model is only reached to end the call.
GPT_LIVE = REALTIME_MODEL.startswith("gpt-live")
LIVE_BACKEND_MODEL = (os.getenv("LIVE_BACKEND_MODEL") or "gpt-6-luna").strip()
# OpenAI's Fast mode for the backend ("priority", 2x token price); "default" turns it off
LIVE_BACKEND_TIER = (os.getenv("LIVE_BACKEND_TIER") or "priority").strip()
# service tier header on the voice session itself; empty = the account default
LIVE_SERVICE_TIER = os.getenv("LIVE_SERVICE_TIER", "").strip()

# Shown on the results, where calls are grouped by it.
VOICE_LABEL = f"OpenAI {REALTIME_VOICE} (GPT-Live)" if GPT_LIVE else {
    "elevenlabs": f"ElevenLabs {ELEVEN_MODEL}",
    "cartesia": f"Cartesia {CARTESIA_MODEL.removeprefix('cartesia/')}",
}.get(VOICE_PROVIDER, f"OpenAI {REALTIME_VOICE}")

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
