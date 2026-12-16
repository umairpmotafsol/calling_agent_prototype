"""Turns LiveKit usage counters and call duration into an itemised cost estimate."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from .config import KRISP_LEVEL, ROOT

PER_M = 1_000_000


@lru_cache(maxsize=1)
def load_prices() -> dict[str, Any]:
    with open(ROOT / "pricing.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _match(table: dict[str, Any], model: str) -> Any | None:
    """Longest-prefix match on model name, case-insensitive."""
    model = (model or "").lower()
    keys = [k for k in table if model.startswith(k.lower())]
    return table[max(keys, key=len)] if keys else None


def _line(item: str, qty: float, unit: str, rate: float, per: float = 1.0) -> dict[str, Any]:
    return {"item": item, "qty": round(qty, 3), "unit": unit, "rate": rate,
            "usd": round(qty / per * rate, 6)}


def _realtime_lines(u: dict[str, Any], p: dict[str, float]) -> list[dict[str, Any]]:
    name = u.get("model")
    audio_in, audio_cached = u.get("input_audio_tokens", 0), u.get("input_cached_audio_tokens", 0)
    text_in, text_cached = u.get("input_text_tokens", 0), u.get("input_cached_text_tokens", 0)
    rows = [
        (f"{name} audio in", audio_in - audio_cached, "audio_in"),
        (f"{name} audio in (cached)", audio_cached, "audio_in_cached"),
        (f"{name} text in", text_in - text_cached, "text_in"),
        (f"{name} text in (cached)", text_cached, "text_in_cached"),
        (f"{name} audio out", u.get("output_audio_tokens", 0), "audio_out"),
        (f"{name} text out", u.get("output_text_tokens", 0), "text_out"),
    ]
    return [_line(item, qty, "tokens", p.get(key, 0), PER_M) for item, qty, key in rows if qty]


def _text_lines(u: dict[str, Any], p: dict[str, float]) -> list[dict[str, Any]]:
    name, cached = u.get("model"), u.get("input_cached_tokens", 0)
    rows = [
        (f"{name} in", u.get("input_tokens", 0) - cached, "text_in"),
        (f"{name} in (cached)", cached, "text_in_cached"),
        (f"{name} out", u.get("output_tokens", 0), "text_out"),
    ]
    return [_line(item, qty, "tokens", p.get(key, 0), PER_M) for item, qty, key in rows if qty]


def estimate_cost(*, usage: list[dict[str, Any]], duration_s: float, direction: str) -> dict[str, Any]:
    prices = load_prices()
    minutes = duration_s / 60
    ai: list[dict[str, Any]] = []
    unpriced: list[str] = []

    for u in usage:
        if u.get("type") == "stt_usage":  # caller transcription, billed per token
            p = _match(prices["transcription"], u.get("model", ""))
            if p is None:
                unpriced.append(u.get("model", "?"))
            else:
                name = u.get("label", "Caller transcription")
                ai.append(_line(f"{name} in", u.get("input_tokens", 0), "tokens", p["audio_in"], PER_M))
                ai.append(_line(f"{name} out", u.get("output_tokens", 0), "tokens", p["text_out"], PER_M))
            continue
        if u.get("type") == "tts_usage":  # separate voice, billed per character
            p = _match(prices["tts"], u.get("model", ""))
            if p is None:
                unpriced.append(u.get("model", "?"))
            else:
                ai.append(_line(p.get("label", "Voice"), u.get("characters_count", 0), "chars", p["per_1k_chars"], 1000))
            continue
        if u.get("type") != "llm_usage":
            continue  # turn-detection / interruption usage is not separately billed
        p = _match(prices["realtime"], u.get("model", ""))
        if p is None:
            unpriced.append(u.get("model", "?"))
        elif "per_minute" in p:  # GPT-Live voice, billed by session time
            ai.append(_line(f"{u.get('model')} voice", u.get("session_duration", 0) / 60, "min", p["per_minute"]))
        elif "audio_in" in p:
            ai += _realtime_lines(u, p)
        else:  # a text model, e.g. GPT-Live's backend
            ai += _text_lines(u, p)

    tel = prices["telephony"]
    telephony = []
    if direction in ("inbound", "outbound"):  # phone calls only
        telephony.append(_line(f"Twilio SIP ({direction})", minutes, "min", tel[f"twilio_sip_{direction}"]))
        telephony.append(_line("LiveKit SIP", minutes, "min", tel["livekit_sip"]))
    if direction != "console":  # console runs locally, without a LiveKit server
        telephony.append(_line("LiveKit agent session", minutes, "min", tel["livekit_agent_session"]))
        if KRISP_LEVEL > 0:  # Krisp voice isolation filters the caller for the whole call
            telephony.append(_line("Krisp voice isolation", minutes, "min", tel["livekit_voice_isolation"]))

    ai_usd = sum(x["usd"] for x in ai)
    tel_usd = sum(x["usd"] for x in telephony)
    total = ai_usd + tel_usd
    return {
        "lines": ai + telephony,
        "unpriced": unpriced,
        "ai_usd": round(ai_usd, 6),
        "telephony_usd": round(tel_usd, 6),
        "total_usd": round(total, 6),
        "minutes": round(minutes, 3),
        "per_minute_usd": round(total / minutes, 6) if minutes > 0 else 0.0,
    }
