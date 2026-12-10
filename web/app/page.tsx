"use client";

import { createLocalAudioTrack, type LocalAudioTrack, Room, RoomEvent, Track } from "livekit-client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

type Status = "idle" | "connecting" | "waiting" | "live";
type Line = { id: string; who: string; text: string };

const AGENT_TIMEOUT_MS = 45_000; // a sleeping agent can take 10-20 s to wake up
const AGENT = "Alex";

type PhoneStatus = "idle" | "sending" | "starting" | "dialing" | "active" | "ended" | "failed";
const PHONE_TEXT: Record<PhoneStatus, string> = {
  idle: "",
  sending: "Starting the call…",
  starting: "Alex is getting ready to call…",
  dialing: "Ringing your phone…",
  active: "On the call. It will appear on the results page when it ends.",
  ended: "Call ended. It's on the results page.",
  failed: "The call didn't connect (no answer, busy or blocked). It's on the results page as not connected.",
};

type WaReport = {
  status: "sent" | "delivered" | "read" | "failed";
  error?: { code?: number; title?: string; detail?: string };
};
type WaState = "idle" | "sending" | "sent" | "delivered" | "read" | "noreport";
const WA_TEXT: Record<WaState, string> = {
  idle: "",
  sending: "",
  sent: "Sent. Waiting for WhatsApp to deliver it…",
  delivered: "Delivered to the phone.",
  read: "Delivered and read.",
  noreport: "Sent. Check WhatsApp on that phone.",
};

const MIC_ERRORS: Record<string, string> = {
  NotAllowedError: "Microphone access is blocked. Allow it from the icon next to the web address, then try again.",
  NotFoundError: "No microphone found. Plug in a headset or microphone and try again.",
  NotReadableError: "The microphone is being used by another app. Close that app and try again.",
};

async function openMicrophone(): Promise<LocalAudioTrack> {
  if (!navigator.mediaDevices) throw new Error("This browser can't use the microphone here. Open the https link.");
  try {
    return await createLocalAudioTrack({ echoCancellation: true, noiseSuppression: true, autoGainControl: true });
  } catch (err) {
    const name = (err as Error).name;
    throw new Error(MIC_ERRORS[name] ?? `Could not open the microphone (${name}).`);
  }
}

// the outbound test campaigns (poc/prompts.py CAMPAIGNS): who Alex is calling, and so which opening script
const CAMPAIGNS = [
  { id: "business", label: "A business owner", hint: "Alex asks how they handle after-hours and missed calls." },
  { id: "agency", label: "A marketing agency", hint: "Alex pitches the white-label AI receptionist platform." },
];

// put `line` after the k-th of the agent's lines and any of the caller's lines already there
function insertAfterAgent(lines: Line[], line: Line, k: number): Line[] {
  let seen = 0;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].who !== AGENT) continue;
    if (seen === k) return [...lines.slice(0, i), line, ...lines.slice(i)];
    seen++;
  }
  return [...lines, line];
}

export default function Page() {
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState("");
  const [muted, setMuted] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const room = useRef<Room | null>(null);
  const audio = useRef<HTMLDivElement>(null);
  const follow = useRef(true); // keep the newest line in view, unless the visitor scrolls up

  useEffect(() => () => void room.current?.disconnect(), []);

  // ---- Alex calls a phone number
  const [outboundEnabled, setOutboundEnabled] = useState(false);
  const [phone, setPhone] = useState({ to: "", name: "", campaign: "business", industry: "" });
  const [phoneStatus, setPhoneStatus] = useState<PhoneStatus>("idle");
  const [phoneError, setPhoneError] = useState("");
  const phoneBusy = !["idle", "ended", "failed"].includes(phoneStatus);

  useEffect(() => {
    fetch("/api/outbound")
      .then((r) => r.json())
      .then((d) => setOutboundEnabled(Boolean(d.enabled)))
      .catch(() => setOutboundEnabled(false));
  }, []);

  async function callPhone(e: React.FormEvent) {
    e.preventDefault();
    setPhoneError("");
    setPhoneStatus("sending");
    try {
      const res = await fetch("/api/outbound", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(phone),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "Could not start the call.");
      void followCall(data.room);
    } catch (err) {
      setPhoneError((err as Error).message);
      setPhoneStatus("idle");
    }
  }

  async function followCall(roomName: string) {
    const started = Date.now();
    let connected = false;
    let seen = false; // the room only shows the call once the agent has joined
    setPhoneStatus("starting");
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500));
      let status = "starting";
      try {
        status = (await (await fetch(`/api/outbound?room=${roomName}`)).json()).status ?? "starting";
      } catch {
        continue; // a missed poll is not the end of the call
      }
      if (status === "dialing" || status === "active") {
        seen = true;
        connected ||= status === "active";
        setPhoneStatus(status);
      } else if (status === "ended" && (seen || Date.now() - started > 30_000)) {
        setPhoneStatus(connected ? "ended" : "failed");
        return;
      } else if (Date.now() - started > 60_000 && !seen) {
        setPhoneError("Alex didn't start the call. Please try again in a minute.");
        setPhoneStatus("idle");
        return;
      }
    }
  }

  // ---- Alex sends a WhatsApp message
  const [waEnabled, setWaEnabled] = useState(false);
  const [waReports, setWaReports] = useState(false); // delivery reports are set up
  const [wa, setWa] = useState({ to: "", name: "" });
  const [waState, setWaState] = useState<WaState>("idle");
  const [waError, setWaError] = useState("");
  const waSend = useRef(0); // the latest send; an older one stops following its report

  useEffect(() => {
    fetch("/api/whatsapp")
      .then((r) => r.json())
      .then((d) => {
        setWaEnabled(Boolean(d.enabled));
        setWaReports(Boolean(d.reports));
      })
      .catch(() => setWaEnabled(false));
  }, []);

  async function sendWhatsApp(e: React.FormEvent) {
    e.preventDefault();
    const send = ++waSend.current;
    setWaError("");
    setWaState("sending");
    try {
      const res = await fetch("/api/whatsapp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(wa),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "Could not send the message.");
      if (waReports && data.id) {
        setWaState("sent");
        void followReport(data.id, send);
      } else {
        setWaState("noreport");
      }
    } catch (err) {
      setWaError((err as Error).message);
      setWaState("idle");
    }
  }

  // Meta reports delivery to the webhook a few seconds after accepting the message
  async function followReport(id: string, send: number) {
    const started = Date.now();
    while (Date.now() - started < 90_000) {
      await new Promise((r) => setTimeout(r, 2500));
      if (waSend.current !== send) return;
      let report: WaReport | null = null;
      try {
        report = (await (await fetch(`/api/whatsapp?id=${encodeURIComponent(id)}`)).json()).report;
      } catch {
        continue; // a missed check is not the end of it
      }
      if (waSend.current !== send || !report) continue;
      if (report.status === "failed") {
        const e = report.error ?? {};
        const why = [e.title, e.detail].filter(Boolean).join(": ") || "no reason given";
        setWaError(`WhatsApp couldn't deliver it (${why}${e.code ? `, code ${e.code}` : ""}).`);
        setWaState("idle");
        return;
      }
      setWaState(report.status);
      if (report.status === "read") return;
    }
    if (waSend.current === send) setWaState((s) => (s === "sent" ? "noreport" : s));
  }

  useEffect(() => {
    const onScroll = () => {
      const page = document.documentElement;
      follow.current = page.scrollHeight - page.clientHeight - window.scrollY < 80;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (lines.length > 0 && follow.current) window.scrollTo(0, document.documentElement.scrollHeight);
  }, [lines]);

  async function start() {
    setStatus("connecting");
    setError("");
    setLines([]);
    setMuted(false);
    follow.current = true;

    const r = new Room();
    let mic: LocalAudioTrack | undefined;
    room.current = r;
    let timer: ReturnType<typeof setTimeout> | undefined;

    r.on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind !== Track.Kind.Audio) return;
      clearTimeout(timer);
      audio.current?.appendChild(track.attach());
      setStatus("live");
    });
    r.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((el) => el.remove()));
    r.on(RoomEvent.Disconnected, () => {
      clearTimeout(timer);
      audio.current?.replaceChildren();
      if (room.current === r) room.current = null;
      setStatus("idle");
    });
    r.registerTextStreamHandler("lk.transcription", async (reader, { identity }) => {
      // the caller's own lines come from "caller.text" below; OpenAI's live version of them
      // often writes English in Urdu script for Pakistani accents
      if (identity === r.localParticipant.identity) {
        await reader.readAll().catch(() => undefined);
        return;
      }
      const id = reader.info.attributes?.["lk.segment_id"] ?? reader.info.id;
      const who = AGENT;
      let text = "";
      try {
        for await (const chunk of reader) {
          text += chunk;
          const line = { id, who, text };
          setLines((prev) =>
            prev.some((l) => l.id === id) ? prev.map((l) => (l.id === id ? line : l)) : [...prev, line],
          );
        }
      } catch {
        // the call ended mid-sentence; keep what was received
      }
    });
    // each caller sentence, transcribed by the agent once it is finished; k = how many of
    // Alex's replies had started before it, which says where it goes
    r.registerTextStreamHandler("caller.text", async (reader) => {
      try {
        const { id, k, text } = JSON.parse(await reader.readAll());
        const line = { id: `you-${id}`, who: "You", text: String(text) };
        setLines((prev) => (prev.some((l) => l.id === line.id) ? prev : insertAfterAgent(prev, line, Number(k))));
      } catch {
        // a malformed or cut-off message; skip it
      }
    });

    try {
      const res = await fetch("/api/token", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "Could not start the call.");

      mic = await openMicrophone(); // before connecting, so a mic problem never places a call
      await r.connect(data.url, data.token);
      await r.startAudio();
      await r.localParticipant.publishTrack(mic);
      setStatus((s) => (s === "connecting" ? "waiting" : s));
      if (r.remoteParticipants.size === 0) {
        timer = setTimeout(() => {
          setError("The assistant didn't answer. Please try again in a minute.");
          void r.disconnect();
        }, AGENT_TIMEOUT_MS);
      }
    } catch (err) {
      setError((err as Error).message);
      mic?.stop();
      await r.disconnect();
      setStatus("idle");
    }
  }

  async function toggleMute() {
    await room.current?.localParticipant.setMicrophoneEnabled(muted);
    setMuted(!muted);
  }

  return (
    <main>
      <h1>Talk to Alex, the Anzovia Ai voice assistant</h1>
      <p>
        Alex answers calls for Anzovia Ai, an AI receptionist and voice automation platform for
        businesses and white-label agencies. Ask what it does, how the agency program works or
        which CRMs it connects to, or book a demo. Alex replies in your language, for example
        English or Urdu, and switches when you do.
      </p>

      {status === "idle" ? (
        <div className="controls">
          <button className="primary" onClick={start}>Start call</button>
          <Link className="button" href="/results">View results</Link>
        </div>
      ) : (
        <div className="controls">
          <button onClick={toggleMute} disabled={status === "connecting"}>
            {muted ? "Unmute" : "Mute"}
          </button>
          <button className="end" onClick={() => room.current?.disconnect()}>End call</button>
        </div>
      )}

      <p role="status">
        {status === "connecting" && "Connecting…"}
        {status === "waiting" && "Waiting for Alex. The first call can take up to 20 seconds."}
        {status === "live" && "On the call. Speak normally; you can interrupt."}
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="hint">
        You are talking to an AI. Your voice and transcript are processed by OpenAI, LiveKit and ElevenLabs, and the transcript is shown on the results page.
        Headphones work best.
      </p>

      {status === "idle" && outboundEnabled && (
        <section aria-labelledby="phone-heading">
          <h2 id="phone-heading">Or let Alex call your phone</h2>
          <form className="phone" onSubmit={callPhone}>
            <label>
              Phone number, with country code
              <input
                type="tel"
                required
                autoComplete="tel"
                placeholder="+923001234567"
                value={phone.to}
                onChange={(e) => setPhone({ ...phone, to: e.target.value })}
              />
            </label>
            <label>
              Name
              <input
                autoComplete="name"
                maxLength={60}
                placeholder="Ahmed"
                value={phone.name}
                onChange={(e) => setPhone({ ...phone, name: e.target.value })}
              />
            </label>
            <fieldset>
              <legend>Who is Alex calling?</legend>
              {CAMPAIGNS.map((c) => (
                <label key={c.id} className="choice">
                  <input
                    type="radio"
                    name="campaign"
                    value={c.id}
                    checked={phone.campaign === c.id}
                    onChange={() => setPhone({ ...phone, campaign: c.id })}
                  />
                  {c.label}
                </label>
              ))}
            </fieldset>
            {phone.campaign === "business" && (
              <label>
                City or industry (optional)
                <input
                  maxLength={40}
                  placeholder="Austin"
                  value={phone.industry}
                  onChange={(e) => setPhone({ ...phone, industry: e.target.value })}
                />
              </label>
            )}
            <div>
              <button className="primary" type="submit" disabled={phoneBusy}>
                {phoneBusy ? "Calling…" : "Call me"}
              </button>
            </div>
          </form>
          <p role="status">
            {PHONE_TEXT[phoneStatus]}{" "}
            {(phoneStatus === "ended" || phoneStatus === "failed") && <Link href="/results">View results</Link>}
          </p>
          {phoneError && <p className="error" role="alert">{phoneError}</p>}
          <p className="hint">{CAMPAIGNS.find((c) => c.id === phone.campaign)?.hint}</p>
        </section>
      )}

      {status === "idle" && waEnabled && (
        <section aria-labelledby="wa-heading">
          <h2 id="wa-heading">Or get a WhatsApp message from {AGENT}</h2>
          <form className="phone" onSubmit={sendWhatsApp}>
            <label>
              WhatsApp number, with country code
              <input
                type="tel"
                required
                autoComplete="tel"
                placeholder="+923001234567"
                value={wa.to}
                onChange={(e) => {
                  setWa({ ...wa, to: e.target.value });
                  waSend.current++; // stop following the last message's report
                  setWaState("idle");
                }}
              />
            </label>
            <label>
              Name
              <input
                autoComplete="name"
                maxLength={60}
                placeholder="Ahmed"
                value={wa.name}
                onChange={(e) => setWa({ ...wa, name: e.target.value })}
              />
            </label>
            <div>
              <button className="primary" type="submit" disabled={waState === "sending"}>
                {waState === "sending" ? "Sending…" : "Send message"}
              </button>
            </div>
          </form>
          <p role="status">{WA_TEXT[waState]}</p>
          {waError && <p className="error" role="alert">{waError}</p>}
          <p className="hint">WhatsApp only lets a business start a chat with an approved message template.</p>
        </section>
      )}

      <ol aria-label="Transcript">
        {lines.map((l) => (
          <li key={l.id}><b>{l.who}</b><div dir="auto">{l.text}</div></li>
        ))}
      </ol>
      <div ref={audio} hidden />
    </main>
  );
}
