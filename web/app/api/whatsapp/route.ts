import { latestReport } from "../../../lib/whatsapp-status";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const E164 = /^\+[1-9]\d{6,14}$/;

function config() {
  const {
    META_API_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TEMPLATE, WHATSAPP_TEMPLATE_LANG,
    META_GRAPH_VERSION, OUTBOUND_COUNTRY_CODES,
  } = process.env;
  if (!META_API_TOKEN || !WHATSAPP_PHONE_NUMBER_ID) return null;
  return {
    token: META_API_TOKEN,
    phoneId: WHATSAPP_PHONE_NUMBER_ID.trim(),
    // hello_world exists on every WhatsApp test account; any other template gets the name as {{1}}
    template: (WHATSAPP_TEMPLATE || "hello_world").trim(),
    lang: (WHATSAPP_TEMPLATE_LANG || "en_US").trim(),
    graph: `https://graph.facebook.com/${(META_GRAPH_VERSION || "v23.0").trim()}`,
    countries: (OUTBOUND_COUNTRY_CODES ?? "").split(",").map((c) => c.trim()).filter(Boolean),
  };
}

const fail = (error: string, status: number) => Response.json({ error }, { status });

// Meta's error codes, in words a visitor can act on
function explain(code: number | undefined, fallback: string): string {
  switch (code) {
    case 131030:
      return "This number isn't on the test number's allowed list. Add it in Meta: WhatsApp → API Setup → To.";
    case 132000:
    case 132001:
      return "The WhatsApp message template is missing or not approved for this language.";
    case 131026:
      return "This number can't receive WhatsApp messages (not on WhatsApp, or an old app version).";
    case 190:
      return "The Meta access token is invalid or has expired.";
    case 100:
    case 200:
      return "The Meta token can't use this WhatsApp number. Assign the WhatsApp account to the system user.";
    default:
      return fallback;
  }
}

// GET -> { enabled, reports }   whether the page should offer WhatsApp messages, and whether
//   delivery reports will come (the webhook is set up)
// GET ?id=<message id> -> { report }   the latest delivery report Meta sent for that message
export async function GET(req: Request) {
  const id = new URL(req.url).searchParams.get("id");
  if (!id) {
    const reports = Boolean(process.env.META_APP_SECRET && process.env.WHATSAPP_VERIFY_TOKEN);
    return Response.json({ enabled: Boolean(config()), reports });
  }
  if (!/^wamid\.[A-Za-z0-9+/=_-]{10,200}$/.test(id)) return fail("Bad message id.", 400);
  try {
    return Response.json({ report: await latestReport(id) }, { headers: { "Cache-Control": "no-store" } });
  } catch (err) {
    console.error("whatsapp report lookup failed:", (err as Error).message);
    return fail("Could not read the delivery report.", 502);
  }
}

// POST { to, name } -> { id }   sends the template message; WhatsApp only allows a template to
// start a conversation, free text is only allowed within 24 hours of the person writing in
export async function POST(req: Request) {
  const cfg = config();
  if (!cfg) return fail("WhatsApp messages are not set up on this site.", 403);

  let body: { to?: unknown; name?: unknown };
  try {
    body = await req.json();
  } catch {
    return fail("Bad request.", 400);
  }
  // keep only the + and digits: a pasted number often carries invisible direction marks or
  // special spaces; NFKC turns full-width digits and ＋ into plain ones
  const to = String(body.to ?? "").normalize("NFKC").replace(/[^\d+]/g, "");
  const name = String(body.name ?? "").trim().slice(0, 60);

  if (!E164.test(to)) return fail("Enter the number with its country code, like +923001234567.", 400);
  if (cfg.countries.length && !cfg.countries.some((c) => to.startsWith(c))) {
    return fail(`This site can only message numbers starting with ${cfg.countries.join(" or ")}.`, 400);
  }

  const template: Record<string, unknown> = { name: cfg.template, language: { code: cfg.lang } };
  if (cfg.template !== "hello_world") {
    template.components = [{ type: "body", parameters: [{ type: "text", text: name || "there" }] }];
  }

  try {
    const res = await fetch(`${cfg.graph}/${cfg.phoneId}/messages`, {
      method: "POST",
      headers: { Authorization: `Bearer ${cfg.token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ messaging_product: "whatsapp", to: to.slice(1), type: "template", template }),
      cache: "no-store",
    });
    const data = await res.json();
    if (!res.ok) {
      const e = data?.error ?? {};
      console.error("whatsapp send failed:", e.code, e.error_subcode, e.message);
      return fail(explain(e.code, "WhatsApp didn't accept the message. Please try again."), 502);
    }
    return Response.json({ id: data?.messages?.[0]?.id ?? null, template: cfg.template });
  } catch (err) {
    console.error("whatsapp send failed:", (err as Error).message);
    return fail("Could not reach WhatsApp. Please try again.", 502);
  }
}
