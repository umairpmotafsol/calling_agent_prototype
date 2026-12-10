// Delivery reports for WhatsApp messages sent from the home page. Meta posts them to
// /api/whatsapp/webhook; the page reads them back by message id. Phone numbers are not stored.
import { Pool } from "pg";

export type Report = {
  status: "sent" | "delivered" | "read" | "failed";
  error?: { code?: number; title?: string; detail?: string };
};

const SCHEMA = `CREATE TABLE IF NOT EXISTS whatsapp_status (
  message_id text NOT NULL,
  status text NOT NULL,
  error jsonb,
  at timestamptz NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, status)
)`;

let pool: Pool | undefined;
let ready: Promise<unknown> | undefined;

async function db(): Promise<Pool | null> {
  const { DATABASE_URL } = process.env;
  if (!DATABASE_URL) return null;
  pool ??= new Pool({ connectionString: DATABASE_URL, max: 1, connectionTimeoutMillis: 10_000 });
  ready ??= pool.query(SCHEMA).catch((err) => {
    ready = undefined; // try again on the next request
    throw err;
  });
  await ready;
  return pool;
}

export async function saveReport(messageId: string, report: Report, at: Date): Promise<void> {
  const p = await db();
  if (!p) return;
  await p.query(
    `INSERT INTO whatsapp_status (message_id, status, error, at) VALUES ($1, $2, $3, $4)
     ON CONFLICT (message_id, status) DO NOTHING`, // Meta sometimes sends the same report twice
    [messageId, report.status, report.error ? JSON.stringify(report.error) : null, at],
  );
}

// failed wins over everything; otherwise the furthest the message got
const RANK = { sent: 1, delivered: 2, read: 3, failed: 4 } as const;

export async function latestReport(messageId: string): Promise<Report | null> {
  const p = await db();
  if (!p) return null;
  const { rows } = await p.query<Report>(
    "SELECT status, error FROM whatsapp_status WHERE message_id = $1",
    [messageId],
  );
  rows.sort((a, b) => RANK[b.status] - RANK[a.status]);
  const top = rows[0];
  return top ? { status: top.status, ...(top.error ? { error: top.error } : {}) } : null;
}
