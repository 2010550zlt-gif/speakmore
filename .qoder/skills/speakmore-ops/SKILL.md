---
name: speakmore-ops
description: Operate and verify the SpeakMore/voicedict Windows dictation project. Use when asked about this project's capabilities, architecture, CLI, verification gates, latency or accuracy evidence, microphone diagnostics, history/usage data, dashboard generation, or Windows packaging; also use before changing product code so the right gate layer and evidence rules are applied.
---

# SpeakMore Operations

日常操作先用 `python sm.py capabilities` 选择主题。用 `python sm.py capabilities --topic dictation --json` 查看快捷键、尾音和会话入口。面向 Codex 的 [中文操作 Skill](../../../.agents/skills/speakmore/SKILL.md) 提供单条链路查询、性能解读及调整流程。本文件保留工程维护、授权和门禁细节。

Run every command from the repository root that contains `sm.py`. Treat `docs/` as the source of truth — capability inventory `docs/CAPABILITIES.md`, dated one-off reports under `本地文件：docs/history/` — and use `sm` instead of re-writing ad-hoc scripts.

## Maintain the current contract

Use `python sm.py docs contract --json` to read source versions, defaults, expected logic counts and registered commands/actions without user data, credentials, devices or network calls. After reviewing intentional changes, synchronize the unique `sm-contract` JSON block in `docs/CLI.md`; `docs check` validates it plus links, not arbitrary prose or every option. Update capabilities, CLI, architecture and this skill together. Finish all edits before `docs check` → `gate logic` → `evidence --json`, since documents are fingerprinted too.

Source defaults, saved configuration and verified runtime receipts are separate. Current source defaults are 1.0.0, `engine=stream`, `stream_model=qwen-audio-3.1-asr-flash-message`, `mode=quick`, `polish_model=qwen-flash`, `polish_timeout=2`, `local_cloud_fallback=true`, `local_refine=false`. The fixed Qwen minimal-repair trial is optional, not the fresh-install default. Never carry a dated personal deployment forward as the current runtime state.

## Orient first

Check `receipt_recent`, `config_differences` and `startup_adjustments` in `deploy check`. The startup profile converts the paired legacy preview defaults only in memory. The CLI checks all 20 receipt settings. For `evidence --strict`, all four latest layers must be present with PASS, integer exit code 0 and explicit source match. Invalid reports also fail the check.

Read `sm guard status --app PATH --json` for guardian heartbeats, stop state, and the separate `recovery` task result, age and recent events. Respect explicit stops. After authorization, use `sm guard enable --app PATH --yes` to register a per-user minute check or migrate a matching `legacy-powershell` task in place. Check `launch_mode=windowless`, `windowless_ready=true`, and a new `last_check.at` with exit code zero after the next trigger. Use `guard disable --app PATH --yes` to remove the task. Recovery can reopen the warm microphone and existing cloud connections. Verify the next check and actual runtime separately.

Use `sm deploy install --package-dir DIR` for an authorized per-user installation, not a launch from a build folder. It verifies hashes, preserves the old program directory and entries, stops instances, installs and synchronizes Desktop/Start Menu/login entries. `sm deploy launch --entry desktop|start-menu|login` exercises a real Windows entry; `sm deploy check` is read-only and checks both direct registry and Windows StdRegProv, installed hashes, runtime hotkey and guardian target. Any disagreement is a failure, never presumed stale WMI data. Deployment does not authorize recording or paid tests.

For authorized fault recovery checks use `sm guard verify --app PATH --target desktop|core --yes --result-file NEW.json`. It requires a consistent canonical installation and a verified idle core with a receipt under 20 seconds old and a fresh idle reply over the control pipe, terminates the selected process by creation identity, and waits up to 60 seconds for the existing guardian to restore a new verified core and hotkey. The verifier never launches the app itself. This interrupts processes and is separate from read-only `guard status`.

Prefer CLI/background changes over UI automation. All config fields are accessible with `sm config get` / `sm config set --file PATCH.json` (or repeated `--set KEY=JSON`), with validation, backup and atomic writes. Switch local engines with `sm local configure --engine local-http --model Qwen3-ASR-1.7B-Q8_0 --no-cloud-fallback`; manage the existing Qwen deployment with `sm local server-start/server-status/server-stop --model 1.7b`; query/stop/restart a selected desktop executable with `sm app status/stop/restart --app PATH`. Elevated desktop instances require `--elevated` and user-controlled UAC. Config writes require restart and do not prove the live runtime loaded them. `sm local test/live --engine local-http` validates HTTP Qwen, while `--engine local` uses native SenseVoice. Only run live microphone capture with user authorization. Never substitute page clicks for a missing CLI operation: implement the CLI entry and document its side effects.

```powershell
python sm.py status
python sm.py doctor
python sm.py evidence --json
```

Read only what the task needs:

- Capability inventory and boundaries: `docs/CAPABILITIES.md`
- End-to-end user workflows and usable entry points: `docs/CORE-CAPABILITIES.md`
- Stable docs index (directory map, quick paths, CLI & skill overview): `docs/README.md`
- Architecture and IPC: `docs/ARCHITECTURE.md`
- Full CLI reference: `docs/CLI.md`
- Gate definitions and current baseline: `docs/VERIFICATION.md`
- Run, key, mic, build, publish: `docs/OPERATIONS.md`
- Remaining work: `docs/ROADMAP.md`
- Dated reports (frozen evidence, append-only): `docs/history/`

## Choose the workflow

### Verify a product change

```powershell
python sm.py gate logic          # 392 expected: 20 regression + 95 product + 108 CLI + 4 audit + 7 optimization + 26 local fallback + 28 live experience + 13 clipboard compatibility + 29 trace/gating + 7 remote polish switch + 8 clipboard owner + 29 history mutations + 10 deployment + 8 recovery/icons; no mic/clipboard/cloud
python sm.py gate synthetic --evidence <dir>   # judge existing evidence; does NOT collect
python sm.py gate device --evidence <dir>      # judge existing capture evidence
python sm.py gate human --evidence <dir>       # judge existing human evidence
python sm.py docs check
```

For non-logic layers `--evidence` is required; a missing directory exits 2. The command only re-judges JSON and records `judgement_mode=evidence-judgement`, the evidence source, its declared date, per-file hashes and the product version. It does not record audio, call the cloud, or wait for a human. Never describe a new judgement directory as a new measurement batch. Report the exact run id under `validation/runs/<id>/` and the exit code. Do not collapse layers.

For desktop hotkey usability, distinguish the UI's `reserved`, `degraded` and unavailable states from proof that a target application accepts injected text. Web preview is intentionally disconnected and never listens for global hotkeys. If permissions may differ, use the read-only `python sm.py hotkey check --pid <core PID> --pid <target PID> --json`; do not recommend changing system policy. An explicitly requested elevated launch uses `python sm.py local launch --app <SpeakMore.exe> --elevated --background`, requires user-confirmed UAC, and must be followed by a token check.

### Diagnose latency or recognition

```powershell
python sm.py history check --json
python sm.py history usage --json
python sm.py history costs --days 30 --model fun-asr-realtime --json
python sm.py history list --query <keyword> --json
python sm.py history list --limit 10 --details --json
python sm.py trace list --limit 10 --json
python sm.py trace get --session-id <id> --json
python sm.py trace gate --raw '100种' --candidate '一百种' --json
python sm.py clipboard owner-check --json
python sm.py evidence --json
python sm.py evidence --history
```

Use `release_to_done_ms` for release→result. Do not present `elapsed_ms` (speaking duration) as tail latency. For model/parameter questions, read `validation/runs/20261020-asr-models/` before proposing changes; the current defaults are 40 ms blocks and 800 ms VAD.

The default history CLI list takes `release_to_done_ms` from the first ASR attempt; it excludes later LLM correction and delivery. Use `history list --details --json` to read per-session `timings.release_to_input_ms`, `text_processing` candidate/outcome/reason and full sanitized attempt metrics. Preserve missing values in older records. Do not treat transcript changes alone as accuracy improvements or prewritten references as proof of exact spoken wording.

Use `python sm.py history review --out <new-dir> --json` to review three chronological batches and replay current guard rules without cloud calls. Local exports contain transcripts. New logs link response/candidate, guard decision, selected source and delivery input/phases. Missing historical request IDs and receiver text remain unknown; input issued is not target-app readback.

The desktop 链路日志 page uses existing local IPC, not a new HTTP service. It shows recorded ASR metadata, actual model request arguments without headers, raw response, gate checks, selection and delivery. Receiver observation is limited to trusted insertion events in the app's own trial textarea; external apps are unverified. Numeric policy `equivalent` accepts equal quantities across Chinese/Arabic formats; `warn` logs numeric changes without blocking and `strict` requires literal numeric tokens. Old missing fields are never reconstructed. Keep the frozen prompt/model during the observation period; propose a new prompt separately from deployment.

When delivery write takes almost exactly five seconds, inspect `clipboard owner-check`: it sends only bounded WM_NULL probes to existing product windows and a new message-pumping hidden window. It never opens/writes the clipboard, reads text or injects input. The clipboard ownership window must pump messages on its own thread; the stdio thread cannot own it while blocked on stdin. Runtime receipts expose `clipboard_owner_version` and HWND/thread identity; compare with the probe. `delivery.write_phases` splits empty/set within the existing write total and must not be added to that total again. A responsive owner probe is not measured paste latency or receiver readback.

### Diagnose the microphone

```powershell
python sm.py mic                                          # list devices only
python sm.py mic -d <index> -s 6                          # record and show level/spectrum
python sm.py mic -d <index> --save validation\runs\mic.wav --asr   # default 5 s
```

`--save` or `--asr` always enters recording; they never silently fall back to listing devices. `--asr` requires `--save`, and an ASR failure returns exit 2. Ask before recording or sending audio. Interpret "no signal / noise only / clipping / speech-like" from `miccheck.py`; do not declare hardware failure from one threshold.

### Rebuild the dashboard

```powershell
python sm.py report --open
python sm.py report --db <path> --out <dir>
```

Default input is `VOICEDICT_DATA_DIR/history.sqlite3` (or `%LOCALAPPDATA%\Voicedict`). A missing or corrupt database returns 2 and must not fall back to the personal default database. Output is `<out>/dist/index.html` (default `reports/speakmore-report/dist/index.html`). It embeds real transcript text. Before publishing, check the site access policy; never publish real text publicly without explicit confirmation.

### History health, paid benchmarks and packaging

```powershell
python sm.py history check --json      # corrupt DB -> exit 2; absent DB is first use
python sm.py history diagnose --json   # read-only: journal/page/file times
python sm.py history backup --json     # consistent SQLite snapshot + raw WAL/SHM copies
python sm.py history recover --out scratch\recovered.sqlite3 --json   # rows into a NEW file
python sm.py history audio --session-id <id> --out <new-file.wav>     # read-only export; refuses overwrite
python sm.py history delete --session-id <id> --yes                   # or --all; automatic verified backup; corrupt DB refused
python sm.py history organize --session-id <id> --yes                 # paid; gate block preserves text, actual usage retained
python sm.py key status --json         # missing / unreadable / readable + env scope
python sm.py key set --file <path>     # or --stdin; never a CLI argument, never echoed
python sm.py key forget --yes
python sm.py key import-legacy         # from ~/.bailian/config.json; missing -> exit 2
python sm.py key verify --yes          # one minimal cloud auth handshake
python sm.py budget --json             # request budget ledger
python sm.py bench warm --yes --model qwen-audio-3.1-asr-flash-message --idle 5
python sm.py bench realtime --yes --models qwen-audio-3.1-asr-flash-message --modes stream --rounds 2
python sm.py bench http                # plan only, zero requests; --yes forwards consent and caps
python sm.py bench local --model <ID>  # pure local; --python selects the isolated venv interpreter
python sm.py bench compare-local       # offline; writes reports/local-vs-cloud.json
python sm.py rescore
python sm.py build
```

`bench realtime/warm/http` call the cloud and cost money; obtain explicit consent before running with `--yes`. `bench http` without `--yes` only prints the request plan. `bench local/compare-local` are local/offline and need no consent. They use project-local audio under `validation/assets/`, the product credential resolver, and a request-time budget reservation from `validation/pricing.json`; unknown prices or exhausted limits are refused. Empty batches, missing results, or any failed round return 1; invalid arguments/assets return 2. `history organize` is a normal product call (not bench budget). Both history mutations go through the live core when running, update its cache, and emit a body-free history-changed event for desktop refresh. Offline operations hold the core instance reservation and disable retention cleanup on open. Never fall back to direct database writes on pipe errors or old-core rejection; a timeout has unknown outcome and must not trigger automatic retry. Deletion automatically verifies a SQLite backup plus target audio before deleting; backups contain private content and remain local after deletion. Strict write/usage failures and concurrent edits return nonzero. Gate block leaves session text unchanged but preserves actual usage. Partial audio cleanup reports committed DB counts, backup and remaining files with nonzero exit. `rescore` reports raw and normalized CER plus valid/failure counts; samples are bound to a reference by recorded value, then audio sha256, then a weak duration fallback that is reported separately. `build` rebuilds the Python core, UI, installers and SHA-256 manifest; it does not install or publish.

Live session control: `python sm.py session status|stop|cancel` talks to a running core over a named pipe (`vdict/control.py`, current-user DACL, whitelist status/start/stop/cancel plus confirmed history.delete/history.organize); no instance exits 2. `session start` begins microphone capture and requires `--yes` plus user authorization. `python sm.py uia info` is a read-only UIA probe; it never touches the clipboard or injects input. `trace.receiver` stays UI-only on purpose: the CLI cannot produce trusted renderer events.

For the default message model, keep routine live checks to five audio requests: three tasks over one WebSocket using `bench warm` (immediate reuse and 5-second idle reuse), followed by two real-time paced `bench realtime` rounds. Review tail latency, normalized CER and WS errors; do not expand into a multi-model matrix unless requested. Reference audio is synthetic test material and does not establish human-speech accuracy. Microphone checks are a separate user-authorized activity.

Clipboard diagnostics are split by side effect. `python sm.py clipboard check --json` is read-only and never prints clipboard content. `python sm.py clipboard test --yes --json` creates a controlled window, temporarily replaces clipboard contents, injects test input and attempts restoration; get explicit user consent before running it. This is not part of `gate logic` and must not be run as an unattended test.

Hotword operations: `python sm.py hotwords status` reads configured vocabulary state. `python sm.py hotwords sync --yes` calls the cloud vocabulary endpoint and changes the configured vocabulary id; obtain explicit consent before the external call.

## Hard rules

1. Never claim a layer passed without `validation/runs/<id>/report.json` showing PASS and exit 0.
2. Keep evidence layers separate: logic ≠ synthetic ≠ device ≠ human; TTS ≠ human speech; synthetic keys ≠ physical keys.
3. Non-logic gates judge existing evidence only. Do not present re-judgement as new collection or device/cloud execution.
4. Preserve failure history; add a new dated report instead of rewriting old reports.
5. Do not change `EXPECTED_LOGIC_COUNTS` without adding or removing the corresponding tests.
6. Do not weaken timeouts, focus checks, clipboard safeguards, or silent-data rules to make a test pass.
7. While investigating, `history`, `export`, and `report` are read-only with respect to the product database; never delete or mutate user history without an explicit request. `history delete/organize` are explicit mutation entries requiring `--yes`; back up before deleting, and a corrupt database is refused untouched.
8. If the database is corrupt, run `history check`, then `history diagnose` and `history backup` (consistent SQLite snapshot) before any recovery attempt; use `history recover --out <new file>` to salvage rows. Never delete, recreate or edit the original in place.
9. Do not put API keys, credentials, or raw audio into logs, docs, reports, or the dashboard. Credential discovery is not cloud authentication; `key verify` needs explicit consent.
10. Do not publish the site, push code, or trigger paid calls without explicit user confirmation. `bench` reserves budget from `validation/pricing.json` before every request; refuse when the ledger is exhausted.
11. Keep the Python core as the single owner of audio, hotkey, clipboard and storage; do not duplicate that lifecycle in the UI.
12. When a document and the code disagree, trust the code and fix the document, then run `python sm.py docs check`.
13. Any snapshot-covered edit, including docs, invalidates previous source fingerprints. Re-run logic after all edits; keep old device/human results historical rather than re-judging them just to create an apparent current PASS. Non-logic gates judge only the newest batch per category; new collection needs separate authorization.
14. Existing acceptance tooling requires 50 samples per condition; this is not permission to launch a new paid batch. Review existing evidence and obtain bounded collection approval first. For those batches: the acceptance tool and `evidence_gate.TARGET` must use the same threshold, otherwise a 50/50 batch is written out as FAIL. Before pasting, the acceptance receiver must put the OS keyboard focus on the receiver widget's own HWND (`GetGUIThreadInfo.focus == box.winfo_id()`), not on the toplevel: Tk only dispatches key messages when the focus sits on the widget window, so injected keys otherwise stay queued in the Win32 message queue and the paste silently never arrives. The receiver may re-issue the paste like a user would, but the attempt count, the focus checks and the clipboard content at retry time must stay in the evidence row, and tooling recovery waits must not be counted as product latency.

## Current known state

- History belongs to the persistent user data directory, not a release folder. A corrupt database must appear in status/trace/runtime receipts and the UI. New enabled sessions and sanitized usage have atomic local history-pending files on database failure; disabled transcript history stays disabled. Recovery reads validated table/leaf rows and confirmed exports into a NEW database, automatically includes pending files, and skips raw-page salvage with nonempty WAL. `history restore --from FILE --yes` requires the core offline and verified preservation of the original DB/WAL/SHM. Unknown original totals stay unknown; do not promise complete recovery or fabricate old request/receiver fields.
- `build --icons-only` renders a 1024 px PNG and separate ICO frames; full builds regenerate icons. Main window, tray, executable and shortcuts share the same brand assets. Shortcuts use the external installed resources/speakmore.ico; do not wipe the global Windows icon cache.

- The designated local release is **1.0.0 正式版**, built in `desktop/release/SpeakMore-1.0.0` with standard installer/portable names and SHA256SUMS. The UI label includes 正式版; machine versions remain 1.0.0. Read `docs/CAPABILITIES.md` for scope and check the latest logic evidence. Release naming does not convert runtime readiness into physical-key, human-speech or full Windows logon acceptance.

- The voice bar adapts to engine and model: local and incremental cloud stream models show previews; message now streams cloud intermediate results (`intermediate_result_enabled=true`) with the local SenseVoice draft as fallback before the first cloud result, and local-http/sync provide compact status. Never promise live captions solely from engine=stream.
- Optional warm-mic extreme mode (`mic_warm`, default false; `mic_preroll_ms` default 150, 0–500): the core opens a persistent microphone stream at startup and attaches a bounded in-memory pre-roll ring buffer to the session on keypress, removing device-open latency and leading-audio loss. Privacy boundary changes when enabled: the mic stays open (Windows in-use indicator on), ambient audio lives only in the volatile ring buffer, and audio enters a session — and can be uploaded/saved — only while a keypress session is attached; nothing persists without a session. Stale/unavailable warm stream falls back to per-session cold `Microphone`; an idle watchdog reopens after hot-plug. Enable via `sm config set --set mic_warm=true` (restart required); obtain explicit user acceptance of the privacy change first. Real keypress latency/leading-audio needs human confirmation; offline `WarmMicrophoneTests` are not device/human gates.

- Current default path uses cloud `qwen-audio-3.1-asr-flash-message`; cloud intermediate results drive the HUD during recording (local SenseVoice + VAD draft is the fallback before the first cloud result), and the cloud model supplies the sole final transcript. Synthetic/device/human PASS reports belong to older versions, not current acceptance. Current logic expects 392 checks. Use `sm guard status --app PATH --json` for a read-only check of login supervision and the live runtime. Read the newest report and source-match result rather than copying a past PASS.
- Full-chain read-only tracking (2026-11-16): each ASR attempt records the actual sanitized `run-task` payload (`model_request`: model/parameters/context_present; hotwords collapse to `vocabulary_count`, context to a presence flag — no terms, transcript, credentials or headers), plus `first_result_ms`/`first_intermediate_ms` (anchored to attempt start), `intermediate_count`, `sentence_count`. `core._preview` records `first_preview_source`, `first_local_draft_ms`, `first_cloud_preview_ms`, `cloud_superseded_draft_ms`. All are in-memory counters/timestamps in existing callbacks; persistence stays at session-end `History.put`, so the real-time path is untouched. `trace.view` surfaces them and `missing.actual_model_request` is satisfied by a polish request OR any ASR `model_request`. Receipt: `cloud_stream_version=message-intermediate-v1`, `chain_trace_version=trace-panel-v4`, config projection adds `mic_warm`/`mic_preroll_ms`. Analyze real latency from `history list --details --json` / `trace get --json` rather than launching paid benches; receiver readback stays unknown. Old sessions without these fields remain unknown, never reconstructed.
- Long-press Space is available with `hotkey={ctrl:false,alt:false,shift:false,vk:32}`, `trigger=hold`, `hotkey_hold_ms=400` (200–2000 ms). Use `sm config set`, then restart a verified idle instance. The hook thread uses WM_TIMER, replays short taps as tagged virtual keys for IME, cancels on intervening typing/focus change/Esc, and leaves modifier chords alone. This mode intentionally uses hook capture without OS reservation; it is not a degraded shortcut. The runtime receipt records the hotkey, trigger and threshold. Physical key/IME behavior still needs human verification; offline mocks are not that evidence.
- Remote text correction uses one mode-backed switch: `sm polish off/on/status` controls `quick/organize`. Without `--app`, changes are persisted only and runtime is unknown; with `--app PATH [--elevated]`, require a verified idle instance, restart only if needed, then verify the receipt. The desktop dictation and preferences switches use the same field and affect the next recording without restart. Off skips text correction, not independently configured cloud ASR or ASR fallback. Do not infer current saved or loaded settings from an old trial; query config and the verified runtime receipt. The switch preserves the configured model and prompt.
- Fixed `polish_model=qwen3.7-flash-2026-07-15` with `mode=organize` uses frozen minimal text repair, not general rewriting. Local preview stays raw; remote SSE is fully consumed before delivery, with failure/truncation/protected-content fallback. History `text_processing` retains candidate/outcome/reason and attempts retain prompt hash, TTFT, usage and completion time. Normal product calls are separate from benchmark budget reservations. `sm app status` validates a non-sensitive runtime receipt against core process birth and app process tree; a config file alone still does not prove activation.
- Historical device gate (2026-10-20): PASS, including TTS playback -> real microphone -> cloud ASR -> controlled receiver, 3/3 sentences matched. This is neither current-source acceptance nor human speech.
- `sounddevice` 0.5.x raises inside its finished callback; `vdict/sounddevice_compat.py` keeps that callback tolerant so no "Python-CFI error" modal appears. Playback goes through `OutputStream`, never `sounddevice.play()`.
- `sm key verify --yes` performs a no-audio handshake; the outcome is stored in `%LOCALAPPDATA%\Voicedict\key-verification.json` and `sm key status` then reports "云端鉴权 accepted (<time>)". The budget ledger aggregates every run directory and de-duplicates copies; limits live in `validation/pricing.json` (total 10 CNY, asr 6, organize 5).
- The local `%LOCALAPPDATA%\Voicedict\history.sqlite3` showed a `quick_check` failure during the 2026-10-20 audit; a later read-only check found it readable again (23 sessions/23 calls) and it is backed up. Offline lab experiments reproduce the same signature only when the main database file is overwritten or truncated from outside; the product's own concurrent WAL usage never reproduces it. Root cause tool still unknown; `doctor`/`status` return 2 whenever the database is corrupt or unreadable.
- Install/exit isolation recheck, real-human corpus, admin-window UIA and the public-site privacy decision remain open.
- Default hotkey: `Ctrl+Shift+V`; cancel: `Esc`. The 1.0.0 default model is `qwen-audio-3.1-asr-flash-message`: the first valid cloud preview takes over from any local draft. The HUD hides about 150 ms after key-up by default. The cloud result follows the configured audio tail. SenseVoice also remains an optional standalone local streaming path; `fun-asr-realtime`, `qwen-audio-3.1-asr-flash-streaming` and Paraformer are optional cloud streaming schemes. Sync fallback remains `qwen3-asr-flash`. Hotwords: inline for qwen models; for fun/paraformer a prebuilt vocabulary maintained via `sm hotwords sync` (`asr_vocabulary_id` in config).
- The optional `local-http` Qwen3-ASR engine uses the authenticated loopback endpoint at `http://127.0.0.1:8080/v1/chat/completions`; its Bearer key is read from `local_api_key_file` (an absolute path, default `%LOCALAPPDATA%\Voicedict\api_key.txt`) and must never enter logs or history. `local_cloud_fallback=true` uploads audio to cloud `qwen3-asr-flash` only after local failure. Sparse-speech 29.9 s microphone input has been recognized; continuous long-speech accuracy and packaging remain unverified.

## Key entry points

Space-hold diagnosis: `sm app status --app PATH --json` exposes `runtime.hotkey_diagnostics` with down/start/release counts, last state/time and hook thread liveness. `space-hold-v2` trusts matched hook down/up events, since swallowed Space may be absent from async key state. Diagnostics publish off the keyboard hook every 150 ms on change, with no text or history writes. Counts reset on reinstall/restart; dispatched start is not proof of recording success. Correlate with `sm trace`; never claim physical-key verification from mocks or ready status.

| Concern | File |
|---|---|
| Session state machine | `vdict/core.py` |
| Native text gate and selection | `vdict/gating.py` |
| Read-only chain projection | `vdict/trace.py` |
| Native streaming engine | `vdict/local_stream.py` |
| Frozen text repair prompt | `vdict/text_repair.py` |
| Runtime config receipt | `vdict/runtime_status.py` |
| CLI process management | `vdict/operations.py` |
| Versioned cost estimates | `vdict/costs.py` |
| Hotkey, clipboard, target | `vdict/native.py` |
| Streaming providers | `vdict/providers.py` |
| UIA input discovery | `vdict/uia.py` |
| IPC actions | `vdict/service.py` |
| Session control pipe | `vdict/control.py` |
| History and credentials | `vdict/storage.py` |
| Gate runner | `validation/verify.py` |
| Gate index & source fingerprint | `validation/gate_index.py` |
| CLI behavior tests | `validation/test_cli.py` |
| Audit reproductions | `validation/audit_cli.py`、`validation/test_audit.py` |
| Database corruption lab | `validation/db_corruption_lab.py` |
| Request budget ledger | `validation/budget.py`、`validation/pricing.json` |
| Evidence judge | `validation/evidence_gate.py` |
| Dashboard builder | `reports/speakmore-report/build.py` |
| Desktop shell | `desktop/main.cjs` |

## Handoff

Commit only when requested, by topic, using Conventional Commits (`type: subject`, single-line English). Review status, history and staged content; do not bulk-stage credentials, user databases/transcripts, raw audio, builds or frozen snapshot copies. Damaged refs/objects require preservation and user-approved repair, not reinitialization or discarded work. Do not push, tag, or force anything without separate explicit confirmation.

End with: what changed, which command and run id prove it, what remains unverified, and whether any paid, publishing, or data-retention side effect occurred.

## Local automation (2026-10-28)

`local configure` without `--engine` selects native SenseVoice `local`; unspecified refine/fallback switches preserve saved values. `local test/live` select the current local engine, or `local` if current configuration is cloud; pass `--engine` explicitly for controlled comparisons. Historical 40/50-sample reports are not default permission to rerun paid tests: review existing evidence, then agree on a bounded batch. `polish-test` defaults to 10 samples and caps the batch at 40. Both paid text commands verify the bundled TTS manifest, sample IDs, references and audio hashes before access to credentials. Custom corpora are for local replay only. `polish-eval` may make 76 text requests and needs separate scope approval. `history costs --out <new-dir>` exports metadata-only snapshots, not a bill; overlapping archives cannot be summed and no scheduled task is created.

Use `python sm.py local test --limit 40` for file replay through Core with both microphone paths disabled, cloud disabled, memory history and no delivery; `local configure` backs up and changes product configuration, requiring desktop restart; `local ui-check` builds the UI. The 40 TTS sample report is `validation/runs/20261027T173442741112Z-local-integration/report.json` (40 valid, CER 1.11%, p50/p95 2442/2998 ms). Ordinary substitutions cannot be detected automatically. This run has no real cloud approval. Do not repeat the historical `quick_check` failure as the current state: run `python sm.py history check --json` and report what it returns now (corrupt returns 2, an absent database is first use). Keep tests isolated and leave the original untouched.

## Live local optimization (2026-10-30)

Clipboard compatibility: `python sm.py clipboard check --json` is read-only. `python sm.py clipboard test --yes --json` creates a controlled receiver, temporarily replaces clipboard contents and injects test input after a full backup; it attempts to restore the original unless the user copied new content. Get explicit user consent before running it. Do not substitute it for a human or device gate. Opaque formats use Unicode input without overwriting clipboard contents; focus/cancel/modifier guards remain required. Windows synthesized formats are accounted for by recording the owned clipboard sequence after close, never by ignoring new user copies.

Default `local` uses native SenseVoice + silero VAD with configured language (zh by default). `local_refine` is an opt-in native Qwen 0.6B audio pass in a background thread. Skip segments shorter than 1.2 s; preserve primary on failures and detected digit/English/negation changes. Guards do not estimate correctness. Both native and HTTP local paths may fall back once after release when `local_cloud_fallback` is enabled; cancellation never uploads. Ordinary plausible wrong words do not trigger fallback.

Use `python sm.py local live --seconds 90 --refine` for new real microphone diagnostics (no cloud, clipboard, raw audio or user DB). Initial preview timing starts at recording, not detected speech onset. The new report `20261030T065820972895Z-local-live` had zero capture drops and release→ASR 97.9 ms; no reference labels, so no CER claim. Do not repeat fixed audio to claim field improvement. `local configure --no-refine --no-cloud-fallback` saves local ASR with fallback off and sets `mode=quick` to disable remote text processing. After an authorized restart, verify both settings in the running core’s status receipt. `build --offline --output <new-dir>` reuses installed dependencies and never replaces running package files. `local launch --app <SpeakMore.exe>` starts the real product, which may connect to cloud services according to its saved configuration; it is not the isolated `local test/live` path. Obtain launch/restart authorization first.

Use `sm local live --seconds 30 --rounds 3` to reuse one Core/model across fresh microphone sessions. Empty/punctuation finals get one bounded local raw-context recovery, with low-signal and model speech-event checks; normal finals and cancelled sessions do not. `no_speech` means no usable speech text, not proof of silence or hardware failure. Inspect `attempts.local_diagnostics.vad` and `empty_recovery` on failures. Live still exits 1 if any round has no usable final; do not call this a successful transcription. Runtime `local_stream_version=empty-recovery-v1` identifies the repair. Music/lyrics accuracy remains outside guarantees.

## 常驻健康与实时预览
用 `python sm.py trace stats --window 7d --json` 查询最近 24h、7d 或 30d 的计时、失败状态与可用健康采样。缺失值不计入分位数。health.log 及三份轮转文件各限 1 MiB，仅记录组件状态。first_hud_ms 为预览后两次动画帧的回执时间，未收到回执则未知。app status、guard status、deploy check 查看 health。deploy install 会静默恢复原先运行的实例及原热麦设置，须事先取得相应授权，退出状态不启动。Message 使用本机草稿，云端失败时本机候选仅供复制。禁止自动投递候选。

语音条松手后默认约 150 ms 隐藏（`hud_hide_delay_ms` 可设 0–1000 ms，与尾音并行），成功投递不重显，失败仅短暂提示。按住模式默认继续录约 200 ms 的尾音，使用云端时一起上传。查询 `python sm.py config get --key mic_tail_ms`，可调 0–500 ms，0 关闭，重启后核验运行回执。Esc、显式停止、切换模式和时长上限不补录。松手总耗时包含尾音，勿把补录重复相加。查看完整结果请用主窗口。
