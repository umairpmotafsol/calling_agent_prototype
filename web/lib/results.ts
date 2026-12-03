export type Turn = {
  turn: number;
  e2e_sdk_ms: number | null;
  e2e_state_ms: number | null;
  end_of_turn_ms: number | null;
  response_ms: number | null;
};
export type Line = { who: "caller" | "agent"; text: string; interrupted?: boolean };
export type CallRow = {
  id: string;
  direction: string;
  model: string;
  settings: { turn_silence_ms?: number; voice?: string };
  started_at: string | Date;
  duration_s: number;
  dial_failed: boolean;
  turns: Turn[];
  cost: { minutes: number; lines: { item: string; usd: number }[]; unpriced: string[] };
  transcript: Line[] | null; // null for calls saved before transcripts were stored
};

const latency = (t: Turn) => t.e2e_sdk_ms ?? t.e2e_state_ms;
// calls from before the voice was recorded all used this one
const voice = (c: CallRow) => c.settings.voice ?? "OpenAI marin";
const known = (xs: (number | null)[]) => xs.filter((x): x is number => x != null);

function percentile(values: number[], p: number): number | null {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const k = ((s.length - 1) * p) / 100;
  const lo = Math.floor(k);
  const hi = Math.min(lo + 1, s.length - 1);
  return s[lo] + (s[hi] - s[lo]) * (k - lo);
}

function money(calls: CallRow[]) {
  const m = { ai: 0, livekit: 0, telephony: 0 };
  for (const { item, usd } of calls.flatMap((c) => c.cost.lines)) {
    if (item.startsWith("Twilio") || item === "LiveKit SIP") m.telephony += usd;
    else if (item.startsWith("LiveKit")) m.livekit += usd;
    else m.ai += usd;
  }
  return { ...m, total: m.ai + m.livekit + m.telephony };
}

export function summarise(calls: CallRow[]) {
  const groups = new Map<string, CallRow[]>();
  for (const c of calls) {
    // settings and model change latency and cost, so they are never averaged together
    const silence = c.settings.turn_silence_ms;
    const setting = silence ? `${silence} ms silence` : "semantic";
    const key = JSON.stringify([c.direction, voice(c), setting, c.model]);
    groups.set(key, [...(groups.get(key) ?? []), c]);
  }

  const summary = [...groups].map(([key, cs]) => {
    const [direction, voiceLabel, setting, model] = JSON.parse(key) as string[];
    const turns = cs.flatMap((c) => c.turns);
    const ms = known(turns.map(latency));
    const minutes = cs.reduce((n, c) => n + c.cost.minutes, 0);
    const total = money(cs);
    const perMin = (usd: number) => (minutes > 0 ? usd / minutes : null);
    return {
      key,
      direction,
      voice: voiceLabel,
      setting,
      model,
      minutes,
      calls: cs.length,
      failed: cs.filter((c) => c.dial_failed).length,
      turns: ms.length,
      p50: percentile(ms, 50),
      p95: percentile(ms, 95),
      endOfTurn: percentile(known(turns.map((t) => t.end_of_turn_ms)), 50),
      response: percentile(known(turns.map((t) => t.response_ms)), 50),
      aiPerMin: perMin(total.ai),
      livekitPerMin: perMin(total.livekit),
      telephonyPerMin: direction === "web" ? null : perMin(total.telephony),
      totalPerMin: perMin(total.total),
    };
  });

  return {
    summary: summary.sort((a, b) => a.key.localeCompare(b.key)),
    unpriced: [...new Set(calls.flatMap((c) => c.cost.unpriced))],
    recent: calls.slice(0, 50).map((c) => ({
      id: c.id,
      direction: c.direction,
      voice: voice(c),
      startedAt: new Date(c.started_at).toISOString(),
      durationS: c.duration_s,
      latencies: known(c.turns.map(latency)),
      usd: money([c]).total,
      failed: c.dial_failed,
      transcript: c.transcript,
    })),
  };
}

export type Results = ReturnType<typeof summarise>;
