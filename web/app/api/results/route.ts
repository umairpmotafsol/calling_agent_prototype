import { Pool } from "pg";
import { matches } from "../../../lib/passcode";
import { type CallRow, summarise } from "../../../lib/results";

export const runtime = "nodejs";

let pool: Pool | undefined;

export async function POST(req: Request) {
  const { DATABASE_URL, RESULTS_PASSCODE } = process.env;
  if (!DATABASE_URL || !RESULTS_PASSCODE) {
    return Response.json({ error: "The results page is not configured yet." }, { status: 500 });
  }
  const body = await req.json().catch(() => null);
  if (!matches(body?.passcode, RESULTS_PASSCODE)) {
    return Response.json({ error: "Wrong passcode." }, { status: 401 });
  }

  try {
    pool ??= new Pool({ connectionString: DATABASE_URL, max: 1, connectionTimeoutMillis: 10_000 });
    const { rows } = await pool.query<CallRow>(
      `SELECT id, direction, model, settings, started_at, duration_s, dial_failed, turns, cost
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
