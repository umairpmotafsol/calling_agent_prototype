import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { AgentDispatchClient, RoomServiceClient } from "livekit-server-sdk";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// must match the agent's AGENT_NAME (poc/config.py); a local test agent uses its own name
const AGENT_NAME = process.env.AGENT_NAME || "ci-voice-agent";
const E164 = /^\+[1-9]\d{6,14}$/;
const ROOM = /^out-[0-9a-f]{16}$/;

function config() {
  const { LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, OUTBOUND_PASSCODE, OUTBOUND_COUNTRY_CODES } = process.env;
  if (!LIVEKIT_URL || !LIVEKIT_API_KEY || !LIVEKIT_API_SECRET) return null;
  return {
    url: LIVEKIT_URL,
    key: LIVEKIT_API_KEY,
    secret: LIVEKIT_API_SECRET,
    // calls cost money and reach real people, so the site only places them with this passcode
    passcode: OUTBOUND_PASSCODE ?? "",
    // e.g. "+92,+1"; empty allows any country that Twilio's geo permissions allow
    countries: (OUTBOUND_COUNTRY_CODES ?? "").split(",").map((c) => c.trim()).filter(Boolean),
  };
}

const sha = (s: string) => createHash("sha256").update(s).digest();
const sameSecret = (a: string, b: string) => timingSafeEqual(sha(a), sha(b));
const fail = (error: string, status: number) => Response.json({ error }, { status });

// GET            -> { enabled }      whether the page should offer outbound calls
// GET ?room=...  -> { status }       starting | dialing | active | ended
export async function GET(req: Request) {
  const cfg = config();
  const room = new URL(req.url).searchParams.get("room");
  if (!room) return Response.json({ enabled: Boolean(cfg?.passcode) });
  if (!cfg) return fail("The demo is not configured yet.", 500);
  if (!ROOM.test(room)) return fail("Unknown call.", 400);

  try {
    const participants = await new RoomServiceClient(cfg.url, cfg.key, cfg.secret).listParticipants(room);
    const callee = participants.find((p) => p.identity.startsWith("callee-"));
    const status = callee?.attributes["sip.callStatus"];
    if (status === "hangup") return Response.json({ status: "ended" });
    if (status === "active" || status === "dialing") return Response.json({ status });
    return Response.json({ status: "starting" }); // the agent is joining or about to dial
  } catch {
    // the agent deletes the room when the call ends; before it exists the page still says "starting"
    return Response.json({ status: "ended" });
  }
}

export async function POST(req: Request) {
  const cfg = config();
  if (!cfg) return fail("The demo is not configured yet.", 500);
  if (!cfg.passcode) return fail("Outbound calls are turned off on this site.", 403);

  let body: { to?: unknown; name?: unknown; passcode?: unknown };
  try {
    body = await req.json();
  } catch {
    return fail("Bad request.", 400);
  }
  const to = String(body.to ?? "").replace(/[\s()-]/g, "");
  const name = String(body.name ?? "").trim().slice(0, 60);
  const passcode = String(body.passcode ?? "");

  if (!sameSecret(passcode, cfg.passcode)) return fail("Wrong passcode.", 403);
  if (!E164.test(to)) return fail("Enter the number with its country code, like +923001234567.", 400);
  if (cfg.countries.length && !cfg.countries.some((c) => to.startsWith(c))) {
    return fail(`This site can only call numbers starting with ${cfg.countries.join(" or ")}.`, 400);
  }

  // same metadata as scripts/make_call.py; the agent dials and records the call as outbound
  const room = `out-${randomBytes(8).toString("hex")}`;
  try {
    await new AgentDispatchClient(cfg.url, cfg.key, cfg.secret).createDispatch(room, AGENT_NAME, {
      metadata: JSON.stringify({ phone_number: to, name, reason: "" }),
    });
  } catch (err) {
    console.error("outbound dispatch failed:", (err as Error).message);
    return fail("Could not start the call. Please try again.", 502);
  }
  return Response.json({ room }, { headers: { "Cache-Control": "no-store" } });
}
