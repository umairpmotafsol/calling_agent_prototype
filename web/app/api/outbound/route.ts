import { randomBytes } from "node:crypto";
import { AgentDispatchClient, RoomServiceClient } from "livekit-server-sdk";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// must match the agent's AGENT_NAME (poc/config.py); a local test agent uses its own name
const AGENT_NAME = process.env.AGENT_NAME || "ci-voice-agent";
const E164 = /^\+[1-9]\d{6,14}$/;
const ROOM = /^out-[0-9a-f]{16}$/;
// the agent's test campaigns (poc/prompts.py CAMPAIGNS): which opening script Alex uses
const CAMPAIGNS = ["business", "agency"];
// city or industry for the direct-business script, said aloud: plain words only
const PLACE = /^[\p{L}\p{N} ,.&'-]*$/u;

function config() {
  const { LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, OUTBOUND_COUNTRY_CODES } = process.env;
  if (!LIVEKIT_URL || !LIVEKIT_API_KEY || !LIVEKIT_API_SECRET) return null;
  return {
    url: LIVEKIT_URL,
    key: LIVEKIT_API_KEY,
    secret: LIVEKIT_API_SECRET,
    // e.g. "+92,+1"; empty allows any country that Twilio's geo permissions allow
    countries: (OUTBOUND_COUNTRY_CODES ?? "").split(",").map((c) => c.trim()).filter(Boolean),
  };
}

const fail = (error: string, status: number) => Response.json({ error }, { status });

// GET            -> { enabled }      whether the page should offer outbound calls
// GET ?room=...  -> { status }       starting | dialing | active | ended
export async function GET(req: Request) {
  const cfg = config();
  const room = new URL(req.url).searchParams.get("room");
  if (!room) return Response.json({ enabled: Boolean(cfg) });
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

  let body: { to?: unknown; name?: unknown; campaign?: unknown; industry?: unknown };
  try {
    body = await req.json();
  } catch {
    return fail("Bad request.", 400);
  }
  // keep only the + and digits: a pasted number often carries invisible direction marks or
  // special spaces; NFKC turns full-width digits and ＋ into plain ones
  const to = String(body.to ?? "").normalize("NFKC").replace(/[^\d+]/g, "");
  const name = String(body.name ?? "").trim().slice(0, 60);
  const campaign = String(body.campaign ?? "business");
  const industry = String(body.industry ?? "").trim().replace(/\s+/g, " ");

  if (!E164.test(to)) return fail("Enter the number with its country code, like +923001234567.", 400);
  if (cfg.countries.length && !cfg.countries.some((c) => to.startsWith(c))) {
    return fail(`This site can only call numbers starting with ${cfg.countries.join(" or ")}.`, 400);
  }
  if (!CAMPAIGNS.includes(campaign)) return fail("Choose who Alex is calling.", 400);
  if (industry.length > 40 || !PLACE.test(industry)) {
    return fail("Keep the city or industry to a few plain words, like Austin or home services.", 400);
  }

  // same metadata as scripts/make_call.py; the agent dials and records the call as outbound
  const room = `out-${randomBytes(8).toString("hex")}`;
  try {
    await new AgentDispatchClient(cfg.url, cfg.key, cfg.secret).createDispatch(room, AGENT_NAME, {
      metadata: JSON.stringify({ phone_number: to, name, campaign, industry, reason: "" }),
    });
  } catch (err) {
    console.error("outbound dispatch failed:", (err as Error).message);
    return fail("Could not start the call. Please try again.", 502);
  }
  return Response.json({ room }, { headers: { "Cache-Control": "no-store" } });
}
