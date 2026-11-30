import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { AccessToken, RoomAgentDispatch, RoomConfiguration } from "livekit-server-sdk";

export const runtime = "nodejs";

const AGENT_NAME = "ci-voice-agent"; // must match poc/config.py

function matches(given: unknown, expected: string): boolean {
  if (typeof given !== "string") return false;
  const hash = (s: string) => createHash("sha256").update(s).digest();
  return timingSafeEqual(hash(given), hash(expected));
}

export async function POST(req: Request) {
  const { LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, DEMO_PASSCODE } = process.env;
  if (!LIVEKIT_URL || !LIVEKIT_API_KEY || !LIVEKIT_API_SECRET || !DEMO_PASSCODE) {
    return Response.json({ error: "The demo is not configured yet." }, { status: 500 });
  }

  const body = await req.json().catch(() => null);
  if (!matches(body?.passcode, DEMO_PASSCODE)) {
    return Response.json({ error: "Wrong passcode." }, { status: 401 });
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
