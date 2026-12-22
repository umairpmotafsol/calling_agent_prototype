"""Start an outbound AI call: dispatches the agent into a new room, and the agent dials out.

Alex opens with one of the two test campaign scripts (poc/prompts.py), or with a custom reason.

Examples:
  uv run scripts/make_call.py --to +15551234567 --name John --industry Austin
  uv run scripts/make_call.py --to +15551234567 --name Sarah --campaign agency
  uv run scripts/make_call.py --to +15551234567 --name Sarah \
      --reason "following up on her request for a white-label demo"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import secrets

from _env import require
from livekit import api

from poc.config import AGENT_NAME
from poc.prompts import CAMPAIGNS, DEFAULT_CAMPAIGN


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="E.164 number, e.g. +15551234567")
    ap.add_argument("--name", default="")
    ap.add_argument("--campaign", choices=list(CAMPAIGNS), default=DEFAULT_CAMPAIGN,
                    help="business: script A, to a business owner; agency: script B, to a marketing agency")
    ap.add_argument("--industry", default="", help="city or industry for script A, e.g. Austin or 'home services'")
    ap.add_argument("--reason", default="", help="a custom purpose for the call, instead of the campaign script")
    ap.add_argument("--tier", choices=["standard", "premium"], default="standard",
                    help="premium: gpt-realtime with the cloned Inworld voice (poc/config.py, PREMIUM_*)")
    args = ap.parse_args()

    if not re.fullmatch(r"\+[1-9]\d{6,14}", args.to):
        raise SystemExit("--to must be an E.164 number like +15551234567")
    require("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEKIT_SIP_OUTBOUND_TRUNK_ID")

    metadata = {"phone_number": args.to, "name": args.name, "campaign": args.campaign,
                "industry": args.industry, "reason": args.reason, "tier": args.tier}
    room = f"out-{secrets.token_hex(4)}"
    async with api.LiveKitAPI() as lk:
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=room, metadata=json.dumps(metadata))
        )
    print(f"Calling {args.to} from room {room}. Results are appended to runs/calls.jsonl.")


if __name__ == "__main__":
    asyncio.run(main())
