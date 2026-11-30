"""Start an outbound AI call: dispatches the agent into a new room, and the agent dials out.

Examples:
  uv run scripts/make_call.py --to +15551234567 --name John
  uv run scripts/make_call.py --to +15551234567 --name Sarah \
      --reason "following up on her enquiry about teeth whitening"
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


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="E.164 number, e.g. +15551234567")
    ap.add_argument("--name", default="")
    ap.add_argument("--reason", default="", help="what the call is about (default: appointment reminder)")
    args = ap.parse_args()

    if not re.fullmatch(r"\+[1-9]\d{6,14}", args.to):
        raise SystemExit("--to must be an E.164 number like +15551234567")
    require("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEKIT_SIP_OUTBOUND_TRUNK_ID")

    metadata = {"phone_number": args.to, "name": args.name, "reason": args.reason}
    room = f"out-{secrets.token_hex(4)}"
    async with api.LiveKitAPI() as lk:
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=room, metadata=json.dumps(metadata))
        )
    print(f"Calling {args.to} from room {room}. Results are appended to runs/calls.jsonl.")


if __name__ == "__main__":
    asyncio.run(main())
