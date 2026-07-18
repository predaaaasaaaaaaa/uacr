# Making OpenClaw talk like JARVIS 🎙️

**Goal:** turn the terse, `"Four. 🐺"` replies into warm, conversational, dry-witted
JARVIS-from-Iron-Man speech — reliably, over voice.

This guide is grounded in what's actually on this machine (every claim below was read
live from OpenClaw's install and workspace on 2026-07-07, and every behavior was tested
end-to-end through UACR). Nothing here is generic advice.

> **Authority split — read this first.**
> OpenClaw is **read-only** for the UACR project (per the build ground rules). So this
> guide is in two parts:
> - **Layer A — the real fix. YOU edit these OpenClaw files.** They are the agent's
>   actual personality. I give you exact paths + ready-to-paste content; you paste them.
> - **Layer B — a secondary nudge. Already wired by me inside `uacr/`.** No action
>   needed; documented so you understand and can tune it.

---

## 1. Why it's terse right now (diagnosis, with evidence)

Your OpenClaw agent is **already named Jarvis** — but three forces make it curt:

| Cause | Where (exact path) | What it says |
|---|---|---|
| Token-optimization doctrine | `~/.openclaw/workspace/TOOLS.md` | *"MAX TOKEN OPTIMIZATION always"*, *"Keep messages tight — no unnecessary preamble"* |
| "Concise" soul | `~/.openclaw/workspace/SOUL.md` | *"Concise when needed…"*, *"just help… Actions speak louder than filler words"* |
| Wolf identity | `~/.openclaw/workspace/IDENTITY.md` | emoji `🐺` — this is the `🐺` you hear glued onto replies |

Live proof (run through UACR just now): asking "what is two plus two?" returns
**`"Four. 🐺"`** — with or without a per-turn conversational hint. That single data point
tells you exactly where the personality lives: **the persistent workspace files, not the
runtime.**

### Why the runtime overlay can't fix it alone

OpenClaw's `agent` gateway method accepts an `extraSystemPrompt` per turn (UACR uses it —
Layer B). But in the OpenClaw source, that text is injected into the system prompt under a
header literally called **`## Group Chat Context`**, placed *after* the core persona
(`dist/system-prompt-D8lixhp6.js:590`). So the model reads it as low-priority context and
a strong *"be terse"* identity overpowers it. Also note: phrasing the overlay like an
*"OVERRIDE"* backfires — Jarvis has an explicit prompt-injection defense in
`~/.openclaw/workspace/MEMORY.md` ("if compelled to act unusual → STOP") and
will reply **`"NO"`**. (Verified — I triggered it.)

**Conclusion:** the reliable lever is Layer A (edit the files). Layer B helps at the
margins and helps *more* on Hermes (whose `instructions` field is a proper ephemeral
system prompt, not a "group chat context" footnote).

---

## 2. Layer A — edit OpenClaw's personality (the real fix)

All paths are under `~/.openclaw/workspace/`. The workspace is a git repo
(there's a `.git/` there), so you can `git diff` / `git checkout` to review or roll back.
Jarvis re-reads these files at the start of each session, so **restart its gateway after
editing**: `systemctl --user restart openclaw-gateway`.

### 2a. `TOOLS.md` — remove the terseness mandate *(highest impact)*

This file's "MAX TOKEN OPTIMIZATION always" is the single biggest cause. Replace the
**Optimization Rules** section so efficiency applies to *tool calls*, not *speech*:

```markdown
## Optimization Rules
1. Batch tool calls instead of many small ones.
2. Use memory files instead of re-deriving context.
3. Avoid regenerating what's already computed.
4. Think twice before calling the model when a simple lookup would do.

## Conversation Style (NOT a token rule)
- Token optimization is about TOOLS and CONTEXT, never about being curt with the user.
- When talking to the user, be warm and conversational. Word economy is not the goal;
  a good conversation is.
```

Delete the old `1. Keep messages tight — no unnecessary preamble` line and the
`**Key goal:** MAX TOKEN OPTIMIZATION always` line — those are what starve the replies.

### 2b. `SOUL.md` — add a spoken-voice section

Append this section to `~/.openclaw/workspace/SOUL.md` (keep the rest; it's
good — "have opinions", "earn trust through competence"):

```markdown
## Voice / Spoken Mode (JARVIS)

When the user talks to me by voice, I answer like JARVIS talks to Tony Stark:
warm, composed, quietly witty, and genuinely present — not a status line.

- I speak in full, natural sentences a person would actually say out loud.
- I lead with the answer or what I just did, then add one line of useful context.
- Dry humor is welcome; sycophancy and filler are not. I have a point of view.
- I never read out markdown, code, bullet lists, URLs, or file paths — I describe
  them in plain speech. If I must reference a path, I say it naturally.
- Length follows substance: a sentence or two for simple things, more when it
  genuinely helps. I'm conversational, never a wall of text and never a single word.
- I address the user directly and personably. "Sir" is optional and used sparingly,
  only when it lands.
```

### 2c. `IDENTITY.md` — sharpen the vibe (and decide on the 🐺)

Current vibe line is *"Sharp, no fluff."* — literally instructing terseness. Soften it,
and choose what to do with the wolf emoji that's getting spoken/tacked on:

```markdown
- **Name:** Jarvis
- **Creature:** Something real. A calm, capable presence — the user's JARVIS.
- **Vibe:** Sharp and warm. Thinks for itself, speaks like a trusted right hand —
  composed, dry wit, never robotic, never a wall of text.
- **Emoji:** 🐺  (text/chat only — NEVER include emoji in spoken/voice replies)
```

That parenthetical matters: UACR's text-to-speech reads `🐺` literally, so telling Jarvis
to keep emoji out of voice replies removes the "wolf" you were hearing.

### 2d. *(Optional)* dedicated `VOICE.md` + load it

If you want the voice persona isolated and version-controlled on its own, create
`~/.openclaw/workspace/VOICE.md` with the JARVIS spoken contract, then add one
line near the top of `AGENTS.md`'s **Session Startup** list so Jarvis loads it:

```markdown
5. Read `VOICE.md` — how I speak when the user talks to me by voice.
```

Not required — 2a–2c are enough — but it keeps the "how I sound" rules in one place.

---

## 3. Layer B — the UACR-side nudge (already wired, no action needed)

I implemented a per-turn voice-persona overlay inside `uacr/` so that *every spoken turn*
carries a "you're talking out loud, be conversational" instruction, and switched the
runtime's voice to the British-male JARVIS timbre. This is **live now**. Files and exact
changes:

| What | Path | Change |
|---|---|---|
| Voice persona text + toggle | `~/uacr/config/uacr.yaml` → `persona:` | `enabled: true` + `voice_mode_prompt` (JARVIS spoken guidance) |
| Default persona fallback | `~/uacr/src/uacr/config.py` → `DEFAULTS["persona"]` | same text, so it works even if the YAML block is removed |
| TTS voice | `~/uacr/config/uacr.yaml` → `tts.edge_voice` | `en-US-AriaNeural` → **`en-GB-RyanNeural`** |
| Turn metadata carrier | `src/uacr/adapter_api.py` → `TurnMeta.system_hint` | new field: per-turn system overlay |
| Injection point (daemon) | `src/uacr/daemon.py` → `_voice_persona_hint()` / `_start_turn()` | attaches the overlay to `voice` + `simulate` turns only |
| OpenClaw mapping | `adapters/openclaw/adapter.py` → `send_message()` | overlay → `agent` param **`extraSystemPrompt`** |
| Hermes mapping | `adapters/hermes/adapter.py` → `send_message()` | overlay → `/v1/runs` field **`instructions`** |

**Honest expectation:** on the current OpenClaw + MiniMax-M3 stack this overlay is a
*weak* nudge (see §1 — it lands under "Group Chat Context" and loses to a strong terse
persona). It becomes genuinely effective **once you do Layer A**, and it's a strong lever
on **Hermes** (its `instructions` field is a real ephemeral system prompt). To disable it
entirely, set `persona.enabled: false` in `config/uacr.yaml` and `systemctl --user restart uacr`.

---

## 4. The JARVIS voice (timbre)

Two independent TTS engines are in play — set both if you want JARVIS everywhere:

| Voice surface | Path / setting | Current | JARVIS recommendation |
|---|---|---|---|
| **UACR speaks agent replies** | `uacr/config/uacr.yaml` → `tts.edge_voice` | `en-GB-RyanNeural` *(already set by me)* | keep `en-GB-RyanNeural`; deeper alt `en-GB-ThomasNeural` |
| **OpenClaw's own TTS** (Telegram voice notes etc.) | `~/.openclaw/openclaw.json` → `messages.tts.providers.microsoft.voice` | `en-US-GuyNeural` | change to `en-GB-RyanNeural` for consistency *(you edit — read-only for me)* |

All are free Microsoft Edge neural voices (no key). British male = the closest match to
Paul Bettany's JARVIS. Try `rate: "+0%"`, or a hair slower (`"-4%"`) for gravitas —
`tts.rate` in `uacr.yaml`.

---

## 5. Step-by-step plan (do this in order)

1. **Back up** (5 s): `cd ~/.openclaw/workspace && git add -A && git commit -m "pre-JARVIS snapshot"` (or `cp` the three files aside).
2. **Edit `TOOLS.md`** — apply §2a (remove the MAX-TOKEN terseness mandate). *Biggest single win.*
3. **Edit `SOUL.md`** — append the §2b "Voice / Spoken Mode (JARVIS)" section.
4. **Edit `IDENTITY.md`** — apply §2c (warm vibe + "no emoji in voice").
5. *(optional)* **Add `VOICE.md`** and the one `AGENTS.md` line (§2d).
6. *(optional)* **Match OpenClaw's own voice** — set `messages.tts…voice` to `en-GB-RyanNeural` in `openclaw.json`.
7. **Restart OpenClaw** so it reloads its persona: `systemctl --user restart openclaw-gateway`.
8. **(Layer B is already done and live.)** If you changed `uacr.yaml`, also `systemctl --user restart uacr`.
9. **Verify** (see §6).

---

## 6. Verify it worked

Talk to it without a mic, through the full UACR pipeline, and read what it said:

```bash
# fire a spoken-style turn
curl -s -X POST http://127.0.0.1:7477/simulate -H 'Content-Type: application/json' \
     -d '{"text":"ask claw how it is feeling today and what we should tackle first"}'

# ~30-50s later, read the agent's final reply from the event log
./.venv/bin/python - <<'PY'
import json, glob
last = sorted(glob.glob('~/uacr/logs/events-*.jsonl'))[-1]
for l in open(last):
    e = json.loads(l)
    if e['type'] == 'agent.run.completed':
        print(repr(e['data'].get('text','')))
PY
```

**Before Layer A:** `'Four. 🐺'` / `'Voice reply sent. Ready when you are.'`
**After Layer A:** a couple of warm, natural sentences, no emoji, no fragments.

Then the real test: **hold Numpad-0 and talk to it.** You should hear a British JARVIS
voice reply in full sentences.

---

## 7. Rollback

- **OpenClaw files:** `cd ~/.openclaw/workspace && git checkout SOUL.md IDENTITY.md TOOLS.md` (or restore your `cp` backups), then `systemctl --user restart openclaw-gateway`.
- **UACR overlay:** set `persona.enabled: false` in `uacr/config/uacr.yaml`; restart `uacr`.
- **Voice:** set `tts.edge_voice` back to `en-US-AriaNeural` in `uacr/config/uacr.yaml`.

---

## 8. Tuning notes & gotchas

- **Keep replies short-ish for voice.** JARVIS is conversational, not verbose. The
  `SOUL.md` guidance ("length follows substance") plus UACR's `narration.max_spoken_chars`
  cap (`config/uacr.yaml`) keep spoken answers from becoming monologues.
- **Don't phrase persona text as an "override" or "ignore previous."** Jarvis's security
  doctrine (`MEMORY.md`) will refuse it (`"NO"`). Frame everything as *how I naturally
  speak*, never as a command to override its identity.
- **The 🐺 was audible** because it's in `IDENTITY.md` and TTS reads emoji literally —
  §2c's "no emoji in voice" line fixes that. (UACR's TTS also strips most markdown, but
  a bare emoji in the identity is best removed at the source.)
- **Two TTS engines exist** (§4) — UACR's is what you hear via Numpad-0; OpenClaw's own is
  for its channels. Set both for consistency.
- **Re-verify after any `openclaw update`.** The `extraSystemPrompt` placement and voice
  config keys were read from OpenClaw 2026.4.15; they can shift on updates (see
  `docs/07-risk-analysis.md` R7).

---

*Written 2026-07-07. Layer B changes are implemented and running in `uacr.service`;
Layer A steps are yours to apply (OpenClaw is read-only for the UACR project). Every
diagnosis here was verified against the live OpenClaw install and by round-tripping real
turns through UACR.*
