import { Pool } from "pg";
import { type CallRow, summarise } from "../../../lib/results";

export const runtime = "nodejs";
export const dynamic = "force-dynamic"; // always read the latest calls

let pool: Pool | undefined;

export async function GET() {
  const { DATABASE_URL } = process.env;
  if (!DATABASE_URL) {
    return Response.json({ error: "The results page is not configured yet." }, { status: 500 });
  }

  try {
    pool ??= new Pool({ connectionString: DATABASE_URL, max: 1, connectionTimeoutMillis: 10_000 });
    const { rows } = await pool.query<CallRow>(
      // to_jsonb: tables made before transcripts were stored have no transcript column yet
      `SELECT id, direction, model, settings, started_at, duration_s, dial_failed, turns, cost,
              to_jsonb(calls) -> 'transcript' AS transcript
       FROM calls ORDER BY started_at DESC LIMIT 1000`,
    );
    return Response.json(summarise(rows), { headers: { "Cache-Control": "no-store" } });
  } catch (err) {
    const noTableYet = (err as { code?: string }).code === "42P01";
    if (noTableYet) return Response.json(summarise([]));
    console.error("results query failed:", (err as Error).message);
    return Response.json({ error: "Could not read the results database." }, { status: 502 });
  }
}
