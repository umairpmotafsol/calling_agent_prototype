// Meta's WhatsApp webhook: delivery reports (sent / delivered / read / failed) for messages
// sent from the home page. Set it up in the Meta app under WhatsApp -> Configuration:
// callback URL https://<site>/api/whatsapp/webhook, verify token WHATSAPP_VERIFY_TOKEN, and
// subscribe to the "messages" field. Incoming messages from people are ignored for now.
import { createHmac, timingSafeEqual } from "node:crypto";
import { type Report, saveReport } from "../../../../lib/whatsapp-status";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Meta checks the callback URL once, when it is saved: echo the challenge if the token matches
export async function GET(req: Request) {
  const q = new URL(req.url).searchParams;
  const expected = process.env.WHATSAPP_VERIFY_TOKEN?.trim();
  if (expected && q.get("hub.mode") === "subscribe" && q.get("hub.verify_token") === expected) {
    return new Response(q.get("hub.challenge") ?? "", { headers: { "Content-Type": "text/plain" } });
  }
  return new Response("Forbidden", { status: 403 });
}

// Meta signs each post with the app secret; anything else is rejected
function signedByMeta(raw: string, header: string | null): boolean {
  const secret = process.env.META_APP_SECRET?.trim();
  if (!secret || !header?.startsWith("sha256=")) return false;
  const expected = Buffer.from(createHmac("sha256", secret).update(raw).digest("hex"));
  const given = Buffer.from(header.slice("sha256=".length));
  return given.length === expected.length && timingSafeEqual(given, expected);
}

type Status = {
  id?: string;
  status?: string;
  timestamp?: string;
  errors?: { code?: number; title?: string; message?: string; error_data?: { details?: string } }[];
};
type Payload = {
  entry?: { changes?: { field?: string; value?: { metadata?: { phone_number_id?: string }; statuses?: Status[] } }[] }[];
};

const STATUSES = new Set(["sent", "delivered", "read", "failed"]);

export async function POST(req: Request) {
  const raw = await req.text();
  if (!signedByMeta(raw, req.headers.get("x-hub-signature-256"))) {
    return new Response("Forbidden", { status: 403 });
  }

  let body: Payload;
  try {
    body = JSON.parse(raw);
  } catch {
    return new Response("Bad request", { status: 400 });
  }

  const ours = process.env.WHATSAPP_PHONE_NUMBER_ID?.trim();
  try {
    for (const change of (body.entry ?? []).flatMap((e) => e.changes ?? [])) {
      const value = change.value;
      if (change.field !== "messages" || !value) continue;
      if (ours && value.metadata?.phone_number_id !== ours) continue; // another number's reports
      for (const s of value.statuses ?? []) {
        if (!s.id || !s.status || !STATUSES.has(s.status)) continue;
        const e = s.errors?.[0];
        const report: Report = { status: s.status as Report["status"] };
        if (e) report.error = { code: e.code, title: e.title ?? e.message, detail: e.error_data?.details };
        if (e) console.error("whatsapp delivery failed:", e.code, e.title ?? e.message, e.error_data?.details ?? "");
        await saveReport(s.id, report, new Date(Number(s.timestamp ?? 0) * 1000 || Date.now()));
      }
    }
  } catch (err) {
    // Meta retries on errors, so a database hiccup isn't the end of the report
    console.error("could not save whatsapp report:", (err as Error).message);
    return new Response("Error", { status: 500 });
  }
  return new Response("OK");
}
