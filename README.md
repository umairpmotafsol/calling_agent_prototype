# Cloud Infotech: Voice POC

POC deliverable 1 from the SOW: live inbound and outbound AI phone calls on a custom
LiveKit Agents orchestration layer, running on OpenAI Realtime (`gpt-realtime-2.1-mini`),
with **measured turn latency** and **per-minute AI + telephony cost**.

```
 Caller ── PSTN ──► Twilio SIP trunk ──► LiveKit SIP ──► room ──► agent.py (OpenAI Realtime)
 Callee ◄─ PSTN ─── Twilio SIP trunk ◄── LiveKit SIP ◄──────────┘
                                         CallRecorder → runs/calls.jsonl, runs/turns.csv
                                         scripts/report.py → runs/report.md
```

| File | What it does |
|---|---|
| [agent.py](agent.py) | The agent: phone and web call flow, call time limit |
| [poc/prompts.py](poc/prompts.py) | Alex, the Anzovia Ai assistant: system prompt, pricing guardrail, greetings, outbound campaign scripts |
| [knowledge/anzovia_ai.md](knowledge/anzovia_ai.md) | Knowledge base and approved FAQ answers, loaded into the prompt |
| [web/](web/) | Web demo: page that talks to the agent from a browser |
| [poc/telemetry.py](poc/telemetry.py) | Records latency per turn and usage per call |
| [poc/pricing.py](poc/pricing.py), [pricing.yaml](pricing.yaml) | Turns usage into $ per call and $ per minute |
| [scripts/setup_telephony.py](scripts/setup_telephony.py) | One-time Twilio + LiveKit SIP wiring |
| [scripts/setup_premium_number.py](scripts/setup_premium_number.py) | Makes a number a Premium line (cloned Inworld voice) |
| [scripts/make_call.py](scripts/make_call.py) | Places an outbound call |
| [poc/store.py](poc/store.py) | Saves call measurements to Postgres |
| [scripts/report.py](scripts/report.py) | Latency p50/p95 and $/min benchmark |

## Setup

Requires [uv](https://docs.astral.sh/uv/). It installs the pinned Python 3.12 automatically.

```bash
uv sync
cp .env.example .env        # then fill in the keys
```

### 1. Talk to it locally (no phone needed)

Needs only `OPENAI_API_KEY`.

```bash
uv run agent.py console
```

### 2. Web demo (no phone needed)

Needs the three LiveKit values in `.env`, and `web/.env.local` (copy `web/.env.example`).
Run each in its own terminal, then open http://localhost:3000:

```bash
uv run agent.py dev
cd web && npm install && npm run dev
```

To host it, the page goes on Vercel and the agent on LiveKit Cloud (Vercel can't run it):

```bash
winget install LiveKit.LiveKitCLI
lk cloud auth
lk agent create --secrets-file=.env.agent     # .env.agent: OPENAI_API_KEY, REALTIME_MODEL, REALTIME_VOICE, MAX_CALL_SECONDS
```

On Vercel, set the **Root Directory** to `web` and add `LIVEKIT_URL`, `LIVEKIT_API_KEY`,
`LIVEKIT_API_SECRET` and `DATABASE_URL` as environment variables. Anyone with the link can call and see results. Calls end after
`MAX_CALL_SECONDS` (default 300). Web calls are previews, not the phone benchmark.

**Results:** with `DATABASE_URL` (Postgres, e.g. Neon) set for both the agent and the page, each call's
latency, cost and transcript are saved and shown at `/results` (click a recent call to see its
transcript; calls from before transcripts were saved have none). Phone numbers are not stored.
The results page has no login, so anyone with the link can read the transcripts.
`TURN_SILENCE_MS` switches turn detection and `VOICE_PROVIDER` (`openai`, `elevenlabs` or
`cartesia`) switches the voice; results are grouped by both. Changing voice is only that one
setting (`lk agent update-secrets --secrets VOICE_PROVIDER=cartesia`, or back to `elevenlabs`).
Cartesia goes through LiveKit Inference on the LiveKit keys, which on the free Build plan is
capped at $2.50 of Inference a month; set `CARTESIA_API_KEY` to use your own Cartesia account.
`REALTIME_MODEL=gpt-live-1.1` runs OpenAI GPT-Live instead: one model that listens, speaks with
its own voice and decides when the caller has finished (`VOICE_PROVIDER` and `TURN_SILENCE_MS`
don't apply). In testing (2026-12-16) it was no faster than `gpt-realtime` with a separate voice,
and it said goodbye without hanging up, so the caller ends the call.

**The agent:** Alex, the voice assistant for Anzovia Ai, built from the client's
*Initial POC Voice Agent Training & Knowledge Base*. Alex answers questions from businesses
and agencies, qualifies them and offers a demo, and never quotes prices (the document's
pricing rule). The facts Alex may use are in [knowledge/anzovia_ai.md](knowledge/anzovia_ai.md);
edit that file to change them, then restart or redeploy the agent. Spoken text writes the name
"Anzovia AI": the ElevenLabs voice sometimes reads "Ai" as the word "eye".

**Background noise:** the caller's audio is off while Alex gives the greeting, so noise can't cut
off the AI and recording notice (callers can't talk over it). With `TURN_SILENCE_MS` set,
`SPEECH_THRESHOLD` (default 0.5) sets how loud sound must be to count as speech. In testing,
fans, typing and bangs were ignored at 0.5.

**Other voices:** Krisp voice isolation ([poc/noise.py](poc/noise.py), `livekit-plugins-krisp`)
filters what Alex hears, with Krisp's telephony model for phone callers and the standard model
for web callers. OpenAI's own noise reduction is off while it runs. `KRISP_LEVEL` (0-100,
default 75, 0 = off) sets how strongly it suppresses. It follows whoever speaks first, so a
voice nearby is removed once the caller has spoken; in testing, 100 removed it almost entirely,
75 only partly. Billed per minute by LiveKit Cloud. Transcripts aren't filtered: a second Krisp
filter on the same caller crashed the call at hang-up, before it was saved.

**Languages:** Alex speaks any language: it replies in the language of the caller's latest full
sentence, switches straight away when asked to speak a language, and keeps the current language
for one-word replies like "okay" or "no". `CALLER_LANGUAGES` (e.g. `en,ur`) names the languages
callers usually speak; it doesn't limit them, but it tunes transcription, and Urdu handling
(Urdu script, numbers as English words) is on when Urdu is listed or the list is empty, unless
Hindi is listed. For Urdu, use
`REALTIME_MODEL=gpt-realtime`: in testing, `gpt-realtime-2.1-mini` gave wrong numbers and times
in about 1 in 3 Urdu answers, while the full model got them all right, at about 3x the cost.

### 3. Wire up telephony (once)

Fill in the LiveKit and Twilio values in `.env`, including the project's **SIP URI**
(LiveKit Cloud → Settings → Project). Then:

```bash
uv run scripts/setup_telephony.py
```

This creates the Twilio trunk and the LiveKit trunks and dispatch rule, and writes the IDs
back into `.env`. It is safe to re-run. **It moves the Twilio number onto the trunk, which
replaces the number's current voice webhook.**

**Premium numbers.** Calls to a Premium number run gpt-realtime with the business's cloned voice
on Inworld TTS 2 Flash (`PREMIUM_*` and `INWORLD_*` in `.env`); every other call runs the Standard
settings (`REALTIME_MODEL`, e.g. GPT-Live). Both run in the same agent, so one agent slot is enough:

```bash
uv run scripts/setup_premium_number.py +16202992426
```

It moves that number onto the same Twilio trunk and gives it its own LiveKit inbound trunk and
dispatch rule, which tags its calls `{"tier": "premium"}`. Outbound: `make_call.py --tier premium`.

### 4. Run phone calls

```bash
uv run agent.py dev                           # keep running in one terminal
```

- **Inbound:** call `TWILIO_PHONE_NUMBER`.
- **Outbound:** Alex opens with one of the document's two test campaign scripts:
  `business` (script A, to a business owner, about missed and after-hours calls; `--industry`
  fills in the city or industry) or `agency` (script B, the white-label pitch). `--reason`
  replaces the script with a custom purpose.
  ```bash
  uv run scripts/make_call.py --to +1XXXXXXXXXX --name John --industry Austin
  uv run scripts/make_call.py --to +1XXXXXXXXXX --name Sarah --campaign agency
  uv run scripts/make_call.py --to +1XXXXXXXXXX --name Sarah --reason "following up on her request for a demo"
  ```
- **Outbound from the web page:** the home page shows "Or let Alex call your phone": number,
  name, campaign and an optional city or industry. Anyone with the link can use it, so set `OUTBOUND_COUNTRY_CODES` (e.g. `+92,+1`) in the
  web app's environment to limit which countries it calls. The live agent needs `LIVEKIT_SIP_OUTBOUND_TRUNK_ID` and
  `TWILIO_PHONE_NUMBER` in `.env.agent`. Calls show on the results page as outbound.
- **WhatsApp from the web page:** set `META_API_TOKEN` (a system-user token with
  `whatsapp_business_messaging`) and `WHATSAPP_PHONE_NUMBER_ID` in the web app's environment.
  The home page then shows "Or get a WhatsApp message from Alex", which sends the `hello_world`
  template, or `WHATSAPP_TEMPLATE` with the name as `{{1}}`. `OUTBOUND_COUNTRY_CODES` limits it
  too. On Meta's test number, each recipient must first be added under WhatsApp → API Setup.
  **Delivery reports:** with `META_APP_SECRET` (Meta app → App settings → Basic) and a
  `WHATSAPP_VERIFY_TOKEN` of your choice set, enter `https://<site>/api/whatsapp/webhook` and
  that token in the Meta app under WhatsApp → Configuration, and subscribe to `messages`. The
  form then shows delivered / read, or Meta's reason when a message fails. Reports are kept in
  the `whatsapp_status` table, without phone numbers.

### 5. Benchmark report

```bash
uv run scripts/report.py             # latency p50/p95, $/min
uv run scripts/report.py --twilio    # adds Twilio's actual billed $/min
```

Suggested run for the feasibility report: at least 10 inbound and 5 outbound calls, using the
same script each time (ask what the platform does, ask about pricing, ask to book a demo, say goodbye).

## How it measures

**Latency:** for each agent turn, the time from when the caller stops speaking to when the
agent starts speaking. It comes from LiveKit's own `e2e_latency` and is cross-checked against
user/agent state events. Both start when a local speech detector hears the caller go quiet,
so they include the wait for OpenAI to decide the turn is over. It is measured at the agent; the caller also hears PSTN + SIP
transport on top (typically 100–300 ms round trip). SOW targets: p50 ≤ 800 ms, p95 ≤ 1.5 s.

**Cost:** each call's Realtime token counts come from LiveKit's usage counters and are
multiplied by the unit prices in `pricing.yaml`, as are caller transcription tokens. The
connected minutes on Twilio and LiveKit are priced per minute (Twilio on phone calls only). **The prices in `pricing.yaml` are
estimates; check them against each provider's pricing and the client's plans.**
`--twilio` adds Twilio's billed figures next to the estimate.

## Not in this POC

Booking, CRM sync, human transfer, texting the pricing link, voicemail detection, a cascaded
STT → LLM → TTS pipeline and the Meta channels are out of scope here. Alex takes the
caller's details and says the team will confirm a demo or send the pricing link, and nothing
is saved apart from the call metrics and transcript.
`REALTIME_MODEL` defaults to `gpt-realtime-2.1-mini` as named in the SOW; confirm the model
ID is enabled on the OpenAI account.
