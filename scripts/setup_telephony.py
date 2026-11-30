"""Wire a Twilio number to the agent through LiveKit SIP. Safe to re-run.

  inbound : Twilio number -> Twilio trunk -> LiveKit SIP -> room "call-*" -> agent
  outbound: agent -> LiveKit SIP -> Twilio trunk (digest auth) -> PSTN

Usage:
  uv run scripts/setup_telephony.py

NOTE: attaching the number to the Twilio trunk replaces whatever voice webhook it had.
"""

from __future__ import annotations

import asyncio
import secrets
import string

from _env import require, set_env
from livekit import api
from twilio.rest import Client

from poc.config import AGENT_NAME

NAME = "ci-voice-poc"
SIP_USER = "livekit-poc"


def _password() -> str:
    # Twilio requires >= 12 chars with an upper, a lower and a digit
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(24))
        if any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def setup_twilio(env: dict[str, str]) -> tuple[str, str]:
    """Create or reuse the Twilio trunk; return (termination domain, SIP password)."""
    client = Client(env["TWILIO_ACCOUNT_SID"], env["TWILIO_AUTH_TOKEN"])
    number = env["TWILIO_PHONE_NUMBER"]
    sip_uri = env["LIVEKIT_SIP_URI"]
    if not sip_uri.startswith("sip:"):
        sip_uri = f"sip:{sip_uri}"

    trunk = next((t for t in client.trunking.v1.trunks.list() if t.friendly_name == NAME), None)
    if trunk is None:
        trunk = client.trunking.v1.trunks.create(
            friendly_name=NAME, domain_name=f"{NAME}-{secrets.token_hex(4)}.pstn.twilio.com"
        )
    print(f"Twilio trunk {trunk.sid} ({trunk.domain_name})")
    ctx = client.trunking.v1.trunks(trunk.sid)

    # inbound: send calls to LiveKit
    target = f"{sip_uri};transport=tcp"
    if not any(o.sip_url == target for o in ctx.origination_urls.list()):
        ctx.origination_urls.create(weight=1, priority=1, enabled=True, friendly_name="livekit",
                                    sip_url=target)

    # outbound: fresh credentials for LiveKit to authenticate with
    password = _password()
    creds = client.api.v2010.account.sip.credential_lists.create(
        friendly_name=f"{NAME}-{secrets.token_hex(3)}"
    )
    client.api.v2010.account.sip.credential_lists(creds.sid).credentials.create(
        username=SIP_USER, password=password
    )
    for old in ctx.credentials_lists.list():
        ctx.credentials_lists(old.sid).delete()
    ctx.credentials_lists.create(credential_list_sid=creds.sid)

    # the phone number
    matches = client.incoming_phone_numbers.list(phone_number=number, limit=1)
    if not matches:
        raise SystemExit(f"{number} is not a number on this Twilio account")
    if number not in {p.phone_number for p in ctx.phone_numbers.list()}:
        ctx.phone_numbers.create(phone_number_sid=matches[0].sid)
    print(f"  {number} attached, origination -> {target}")

    set_env({"TWILIO_TRUNK_SID": trunk.sid})
    return trunk.domain_name, password


async def setup_livekit(number: str, termination: str, password: str) -> None:
    async with api.LiveKitAPI() as lk:
        # replace earlier POC objects
        for t in (await lk.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())).items:
            if t.name == NAME:
                await lk.sip.delete_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=t.sip_trunk_id))
        for t in (await lk.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())).items:
            if t.name == NAME:
                await lk.sip.delete_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=t.sip_trunk_id))
        for r in (await lk.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())).items:
            if r.name == NAME:
                await lk.sip.delete_dispatch_rule(
                    api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=r.sip_dispatch_rule_id)
                )

        inbound = await lk.sip.create_inbound_trunk(api.CreateSIPInboundTrunkRequest(
            trunk=api.SIPInboundTrunkInfo(name=NAME, numbers=[number], krisp_enabled=True)
        ))
        await lk.sip.create_dispatch_rule(api.CreateSIPDispatchRuleRequest(
            name=NAME,
            trunk_ids=[inbound.sip_trunk_id],
            rule=api.SIPDispatchRule(
                dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix="call-")
            ),
            room_config=api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME)]),
        ))
        outbound = await lk.sip.create_outbound_trunk(api.CreateSIPOutboundTrunkRequest(
            trunk=api.SIPOutboundTrunkInfo(
                name=NAME, address=termination, numbers=[number],
                auth_username=SIP_USER, auth_password=password,
            )
        ))
    print(f"LiveKit inbound trunk {inbound.sip_trunk_id} -> agent '{AGENT_NAME}'")
    print(f"LiveKit outbound trunk {outbound.sip_trunk_id}")
    set_env({"LIVEKIT_SIP_OUTBOUND_TRUNK_ID": outbound.sip_trunk_id})


def main() -> None:
    env = require("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEKIT_SIP_URI",
                  "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER")
    termination, password = setup_twilio(env)
    asyncio.run(setup_livekit(env["TWILIO_PHONE_NUMBER"], termination, password))
    print(f"Done. Start the agent (uv run agent.py dev) and call {env['TWILIO_PHONE_NUMBER']}.")


if __name__ == "__main__":
    main()
