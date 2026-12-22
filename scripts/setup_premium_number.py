"""Make a Twilio number a Premium line: its calls run gpt-realtime with the cloned Inworld voice
(poc/config.py, PREMIUM_*) instead of the Standard settings. Safe to re-run.

  Twilio number -> Twilio trunk "ci-voice-poc" -> LiveKit SIP -> inbound trunk "ci-voice-premium"
  -> dispatch rule (job metadata {"tier": "premium"}) -> the same agent as the Standard number

Run scripts/setup_telephony.py first: it makes the Twilio trunk this script attaches to.

Usage:
  uv run scripts/setup_premium_number.py +16202992426

NOTE: the number is moved off any other Twilio trunk it is on, and loses any voice webhook.
To undo, attach it back to its old trunk in Twilio and delete the "ci-voice-premium" inbound
trunk and dispatch rule in LiveKit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re

from _env import require
from livekit import api
from twilio.rest import Client

from poc.config import AGENT_NAME

TWILIO_TRUNK = "ci-voice-poc"  # made by setup_telephony.py, sends calls to LiveKit
NAME = "ci-voice-premium"
ROOM_PREFIX = "call-premium"  # starts with "call-", so the agent treats it as a phone call


def setup_twilio(env: dict[str, str], number: str) -> None:
    client = Client(env["TWILIO_ACCOUNT_SID"], env["TWILIO_AUTH_TOKEN"])
    trunk = next((t for t in client.trunking.v1.trunks.list() if t.friendly_name == TWILIO_TRUNK), None)
    if trunk is None:
        raise SystemExit(f"No Twilio trunk named {TWILIO_TRUNK}: run scripts/setup_telephony.py first")
    matches = client.incoming_phone_numbers.list(phone_number=number, limit=1)
    if not matches:
        raise SystemExit(f"{number} is not a number on this Twilio account")
    phone = matches[0]
    if phone.trunk_sid == trunk.sid:
        print(f"{number} is already on Twilio trunk {trunk.sid}")
        return
    if phone.trunk_sid:  # a number belongs to one trunk at a time
        old = client.trunking.v1.trunks(phone.trunk_sid).fetch()
        print(f"{number}: leaving Twilio trunk {old.sid} ({old.friendly_name})")
        client.trunking.v1.trunks(old.sid).phone_numbers(phone.sid).delete()
    client.trunking.v1.trunks(trunk.sid).phone_numbers.create(phone_number_sid=phone.sid)
    print(f"{number}: attached to Twilio trunk {trunk.sid} ({TWILIO_TRUNK})")


async def setup_livekit(number: str) -> None:
    async with api.LiveKitAPI() as lk:
        trunks = (await lk.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())).items
        trunk = next((t for t in trunks if t.name == NAME), None)
        for t in trunks:  # LiveKit routes a called number to one inbound trunk only
            if t is not trunk and number in t.numbers:
                raise SystemExit(f"{number} is already on LiveKit inbound trunk {t.sip_trunk_id} ({t.name})")
        if trunk is None:
            trunk = await lk.sip.create_inbound_trunk(api.CreateSIPInboundTrunkRequest(
                trunk=api.SIPInboundTrunkInfo(name=NAME, numbers=[number], krisp_enabled=True)
            ))
        elif number not in trunk.numbers:
            trunk = await lk.sip.update_inbound_trunk_fields(
                trunk.sip_trunk_id, numbers=[*trunk.numbers, number]
            )
        print(f"LiveKit inbound trunk {trunk.sip_trunk_id} ({NAME}): {list(trunk.numbers)}")

        for r in (await lk.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())).items:
            if r.name == NAME:
                await lk.sip.delete_dispatch_rule(
                    api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=r.sip_dispatch_rule_id)
                )
        rule = await lk.sip.create_dispatch_rule(api.CreateSIPDispatchRuleRequest(
            name=NAME,
            trunk_ids=[trunk.sip_trunk_id],
            rule=api.SIPDispatchRule(
                dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix=ROOM_PREFIX)
            ),
            room_config=api.RoomConfiguration(agents=[api.RoomAgentDispatch(
                agent_name=AGENT_NAME, metadata=json.dumps({"tier": "premium"}),
            )]),
        ))
        print(f"LiveKit dispatch rule {rule.sip_dispatch_rule_id}: -> agent '{AGENT_NAME}', tier premium")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("number", help="E.164 Twilio number, e.g. +16202992426")
    number = ap.parse_args().number
    if not re.fullmatch(r"\+[1-9]\d{6,14}", number):
        raise SystemExit("the number must be E.164, like +16202992426")
    env = require("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET",
                  "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN")
    setup_twilio(env, number)
    asyncio.run(setup_livekit(number))
    print(f"Done. Calls to {number} now run the Premium stack.")


if __name__ == "__main__":
    main()
