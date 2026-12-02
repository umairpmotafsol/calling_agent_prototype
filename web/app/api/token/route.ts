import { randomUUID } from "node:crypto";
import { AccessToken, RoomAgentDispatch, RoomConfiguration } from "livekit-server-sdk";

export const runtime = "nodejs";

// must match the agent's AGENT_NAME (poc/config.py); a local test agent uses its own name
const AGENT_NAME = process.env.AGENT_NAME || "ci-voice-agent";

export async function POST() {
  const { LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET } = process.env;
  if (!LIVEKIT_URL || !LIVEKIT_API_KEY || !LIVEKIT_API_SECRET) {
    return Response.json({ error: "The demo is not configured yet." }, { status: 500 });
  }

  // One private room per call; the agent joins because the token asks for it.
  const room = `web-${randomUUID()}`;
  const token = new AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET, {
    identity: `visitor-${randomUUID()}`,
    ttl: "2m",
  });
  token.addGrant({ roomJoin: true, room, canPublish: true, canSubscribe: true });
  token.roomConfig = new RoomConfiguration({
    maxParticipants: 2,
    agents: [new RoomAgentDispatch({ agentName: AGENT_NAME })],
  });

  return Response.json(
    { url: LIVEKIT_URL, token: await token.toJwt() },
    { headers: { "Cache-Control": "no-store" } },
  );
}
