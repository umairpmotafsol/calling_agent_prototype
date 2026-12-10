"""Krisp voice isolation for the caller's audio.

Phone callers get Krisp's telephony model, web callers the standard one. Each audio stream
needs its own filter, so these build a new one every time they are called.

Only the agent's input is filtered. Don't add a second Krisp filter on the same caller track
(for example in caller_text.py): in testing with livekit-plugins-krisp 0.5.0, two filters on
one track crashed the call's process when the call ended ("Credentials not found for given
stream info"), which cut off saving the call.
"""

from __future__ import annotations

from livekit import rtc
from livekit.agents import room_io
from livekit.plugins import krisp

from poc.config import KRISP_LEVEL

ENABLED = KRISP_LEVEL > 0


def for_participant(participant: rtc.Participant) -> rtc.FrameProcessor[rtc.AudioFrame] | None:
    if not ENABLED or participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
        return None
    if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
        return krisp.voice_isolation_telephony(noise_suppression_level=KRISP_LEVEL)
    return krisp.voice_isolation(noise_suppression_level=KRISP_LEVEL)


def audio_input() -> room_io.AudioInputOptions:
    """What the agent hears. Automatic gain control stays off, as LiveKit does when a
    single filter (rather than a per-caller choice like this one) is given."""
    if not ENABLED:
        return room_io.AudioInputOptions()
    return room_io.AudioInputOptions(
        noise_cancellation=lambda params: for_participant(params.participant),
        auto_gain_control=False,
    )
