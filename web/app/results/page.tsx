"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";
import type { Line, Results } from "../../lib/results";

const ms = (v: number | null) => (v == null ? "–" : `${Math.round(v).toLocaleString("en-US")} ms`);
const usd = (v: number | null) => (v == null ? "not measured" : `$${v.toFixed(4)}`);

function Target({ value, limit }: { value: number | null; limit: number }) {
  if (value == null) return <td>–</td>;
  const ok = value <= limit;
  return <td className={ok ? "" : "error"}>{ms(value)} {ok ? "✓" : "✗"}</td>;
}

function Transcript({ lines }: { lines: Line[] | null }) {
  if (lines == null) return <p className="hint">No transcript: this call was made before transcripts were saved.</p>;
  if (!lines.length) return <p className="hint">Nothing was said on this call.</p>;
  return (
    <ol className="transcript" aria-label="Transcript">
      {lines.map((l, i) => (
        <li key={i}>
          <b>{l.who === "agent" ? "Alex" : "Caller"}{l.interrupted ? " (cut off)" : ""}</b>
          <div dir="auto">{l.text}</div>
        </li>
      ))}
    </ol>
  );
}

export default function ResultsPage() {
  const [data, setData] = useState<Results | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());

  function toggle(id: string) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }

  async function load() {
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/results");
      const json = await res.json();
      if (!res.ok) throw new Error(json.error ?? "Could not load results.");
      setData(json);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => void load(), []);

  if (!data) {
    return (
      <main>
        <h1>Call results</h1>
        {busy && <p role="status">Loading…</p>}
        {error && (
          <>
            <p className="error" role="alert">{error}</p>
            <button onClick={load}>Try again</button>
          </>
        )}
      </main>
    );
  }

  return (
    <main className="wide">
      <h1>Call results</h1>
      <div className="controls">
        <button onClick={load} disabled={busy}>{busy ? "Loading…" : "Refresh"}</button>
        <Link className="button" href="/">Back to call</Link>
      </div>
      {error && <p className="error" role="alert">{error}</p>}

      {data.summary.length === 0 ? (
        <p>No calls recorded yet. Make a call, hang up, then refresh.</p>
      ) : (
        <>
          <h2>Turn latency</h2>
          <p className="hint">
            From the caller going quiet to the agent starting to speak, measured at the agent. The caller
            also hears network and phone-line delay. Targets: p50 ≤ 800 ms, p95 ≤ 1,500 ms.
          </p>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Calls</th><th>Voice</th><th>Turn detection</th><th>Turns</th><th>p50</th><th>p95</th>
                  <th>Wait for end of turn (median)</th><th>Reply generation (median)</th>
                </tr>
              </thead>
              <tbody>
                {data.summary.map((s) => (
                  <tr key={s.key}>
                    <td>{s.direction} ({s.calls})</td>
                    <td>{s.voice}</td>
                    <td>{s.setting}</td>
                    <td>{s.turns}</td>
                    <Target value={s.p50} limit={800} />
                    <Target value={s.p95} limit={1500} />
                    <td>{ms(s.endOfTurn)}</td>
                    <td>{ms(s.response)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h2>Cost per minute (estimated)</h2>
          <p className="hint">
            Measured usage × list prices, to be checked against the OpenAI, LiveKit and Twilio bills. Web
            calls use no phone line, so they have no telephony cost.
          </p>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Calls</th><th>Voice</th><th>Model</th><th>Turn detection</th><th>Minutes</th><th>AI</th>
                  <th>LiveKit agent</th><th>Telephony</th><th>Total</th>
                </tr>
              </thead>
              <tbody>
                {data.summary.map((s) => (
                  <tr key={s.key}>
                    <td>{s.direction} ({s.calls}{s.failed > 0 ? `, ${s.failed} not connected` : ""})</td>
                    <td>{s.voice}</td>
                    <td>{s.model}</td>
                    <td>{s.setting}</td>
                    <td>{s.minutes.toFixed(1)}</td>
                    <td>{usd(s.aiPerMin)}</td>
                    <td>{usd(s.livekitPerMin)}</td>
                    <td>{s.direction === "web" ? "none" : usd(s.telephonyPerMin)}</td>
                    <td><strong>{usd(s.totalPerMin)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.unpriced.length > 0 && (
            <p className="error">No price set for: {data.unpriced.join(", ")}</p>
          )}

          <h2>Recent calls</h2>
          <div className="scroll">
            <table>
              <thead>
                <tr><th><span className="visually-hidden">Transcript</span></th><th>Started</th><th>Type</th><th>Voice</th><th>Length</th><th>Latency per turn (ms)</th><th>Estimated cost</th></tr>
              </thead>
              <tbody>
                {data.recent.map((c) => {
                  const shown = open.has(c.id);
                  const panel = `transcript-${c.id}`;
                  return (
                    <Fragment key={c.id}>
                      <tr className="expandable" onClick={() => toggle(c.id)}>
                        <td>
                          <button
                            className="expand"
                            aria-expanded={shown}
                            aria-controls={panel}
                            aria-label={shown ? "Hide transcript" : "Show transcript"}
                            onClick={(e) => {
                              e.stopPropagation();
                              toggle(c.id);
                            }}
                          >
                            {shown ? "▾" : "▸"}
                          </button>
                        </td>
                        <td>{new Date(c.startedAt).toLocaleString()}</td>
                        <td>{c.direction}</td>
                        <td>{c.voice}</td>
                        <td>{c.failed ? "not connected" : `${Math.round(c.durationS)} s`}</td>
                        <td>{c.latencies.map((v) => Math.round(v)).join(", ") || "–"}</td>
                        <td>{usd(c.usd)}</td>
                      </tr>
                      {shown && (
                        <tr id={panel} className="transcript-row">
                          <td />
                          <td colSpan={6}>
                            <Transcript lines={c.transcript} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </main>
  );
}
