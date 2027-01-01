# Reference

The full technical notes for `hailports`. New here? Start with the [front page](../README.md). For where this is going, read the [master design](DESIGN.md).

Chat, a private note file, and drafts that stick to notes you provide. One command, `hailports`, runs it on macOS (Apple silicon and Intel), Windows 10 and 11, and Linux (Ubuntu, Debian, Fedora, Arch).

It can use a local llama.cpp model, a hosted OpenAI-compatible endpoint, or both.

## Demo

![StackMini demo](stackmini-setup.gif)

Illustrative walkthrough of StackMini chat (with image input), notes with embeddings, grounded drafts that cite your notes, runbooks, idle work, a watchdog, the macOS iMessage bridge, and `hailports doctor`. Mockup, not a live capture. It listens on localhost by default and sends no telemetry.

## Features

- Command line chat against a local OpenAI-compatible server
- Local-first route. A summary, search, triage, or log read finishes on the local model. A production change, a team-facing note, hard code, or an unsure reply escalates with a short brief. A paid CLI starts only if you pass `--execute-escalate` and the local result says to escalate. The same door can sit in front of the grok, claude, codex, and cursor-agent binaries. See `hailports/local_first.py` and `contrib/local-first/`.
- Web chat that lets an interactive turn go ahead of a batch turn
- Optional iMessage poll on macOS
- Telegram, Signal, and Matrix bridge stubs (off until you set a token)
- Web fetch, web search, and news feeds. Page text is cleaned before the model sees it
- Ask / do that reads notes and runbooks, then asks the model. It does not change files
- Grounded drafter. A line without a source citation is held. A quoted scheduling line does not hide a later note. Each skip is logged with its reason and the subject or sender
- Draft queue, story card, sprint packet, and calendar focus blocks as an `.ics` file
- Read-only sprint prep. The local model writes one card per open item, and a draft note is kept only when the comment gate accepts it. See `hailports/sprint_prep.py` and `contrib/sprint_prep/`.
- Focus-aware biweekly plan note. Proposals follow an editable focus config, each run diffs against the last plan and refuses to stage a copy, and fresh wording must stay grounded. See `hailports/sprint_focus.py`.
- Duplicate-card guard, including a near-duplicate title
- Notes database with file and page ingest, bge-small embeddings, and hybrid search
- Freshness check that restarts a dead embed server through the service manager
- Focus list, correction memory that is written back into the prompt and a runbook
- Idle jobs (refresh notes, summarize the thread, digest news, one deep note at a time) so a free model still works. Linked clips for the next item are gathered while the current note is written
- Whole-thread chat memory, a summary when the thread gets long, and `reset`
- Memory budget that restarts a service only through the service manager, and only when the recorded process id still matches
- Login-failure alert to a loopback channel and a local outbox
- Service-file hash
- Plugs for a CRM, a tracker, mail, meetings, and a file library. Placeholder config keeps them off
- Optional TypeSafe System One (Jev) classifier for cheap yes/no, choice, and score judgments. Fail-open. Kill switch `JEV_DISABLE=1`. See `contrib/jev/README.md`

## Modes

Pick the mode in `hailports setup`. Change it later with `hailports mode`.

| Mode | What runs |
| --- | --- |
| local | Every feature uses the local llama.cpp server. Nothing is sent to a hosted model. |
| hybrid | The local model reads, summarizes, retrieves, drafts, and compresses. A cloud model is used only when the reply looks unsure, the request is complex, or the reply is very long. The cloud call gets a short precomputed packet, and the stats line shows how many tokens that saved. |
| api | No local model, no llama.cpp build, and no model download. Chat, notes embeddings, drafts, vision, and web tools call a hosted endpoint. This is the mode for a small machine. |

Hosted providers: any OpenAI-compatible base URL (OpenAI, xAI, OpenRouter, Groq, Together, or another local server), plus Anthropic and Google adapters. The API key belongs in `HAILPORTS_API_KEY` or the OS keychain. It is not written to the config file.

Every reply ends with a stats line that names the provider, for example `hailports-stats provider=local mode=local ...`.

`hailports doctor` checks the mode you picked. In api mode it does not look for a local model.

## Layout

```mermaid
flowchart LR
  setup[hailports setup] --> router[Router]
  router --> local[Local model]
  router --> cloud[Cloud API]
  cli[hailports chat] --> router
  web[hailports serve] --> router
  brain[Notes] --> router
```

Web chat listens on 127.0.0.1 port 8080 and talks to llama-server on port 18080 (no API key, so never publish either port through a tunnel without an access policy). Notes default to port 8078. Embeddings, if you run them, default to port 8097. Change the ports in the config file.

## Requirements

- Python 3.10 or newer
- A few GB of disk for a small model, or about 16 GB for the vision model described in [MODEL.md](MODEL.md)
- On macOS, Xcode command line tools if you build llama.cpp yourself
- On Windows, the prebuilt zip, or Visual Studio build tools if you compile
- On Linux, the Ubuntu prebuilt is tried first. A source build needs cmake and a C++ compiler (`build-essential` on Debian and Ubuntu, `gcc-c++` and cmake on Fedora, `base-devel` and cmake on Arch)

Python packages come from the project file:

```sh
python -m pip install .
```

HEIC photos need the optional extra, which is not installed by default:

```sh
python -m pip install "hailports-appliance[heif]"
```

If that extra is missing, `hailports chat --image photo.heic` stops with that install command. Tests and the interactive wizard driver are the `dev` extra: `python -m pip install ".[dev]"`.

## Quick start

```sh
pipx install .
hailports setup
```

`python -m pip install --user .` then `hailports setup` is the same bootstrap when pipx is not installed. The console command is `hailports` on macOS, Windows, and Linux.

Setup is a guided terminal wizard. It explains each step, accepts `back` and `skip`, and can be run again. `--yes` accepts the defaults without questions. When a step fails, it says what went wrong, how to fix it, and offers a retry. After a model or an API key is in place, `hailports ask "why did the build fail"` answers from the setup log.

The wizard then connects email, notes, and chats, or leaves them off. Native records the apps installed on this computer: Mail, Notes, and Messages on macOS, Outlook and OneNote on Windows. Linux has no native app in that step. Setup does not open those apps and does not read them. The loopback-bridge choice uses the provider and key you configured, sends only the system name and the ports, and keeps a reply only when every URL stays on this computer. `--connect native`, `--connect bridges`, `--connect accounts`, or `--connect skip` picks the path. `--yes` leaves the connection off unless you pass `--connect`.

`--connect accounts` is a different path. You name any account as `name=https://host/login` (eight at most). Each one is its own Microsoft Edge profile, headful, parked in the lower-right corner. Edge is not in this repo. Setup prints `brew install --cask microsoft-edge` on macOS, `winget install --id Microsoft.Edge` on Windows, or writes `state/edge-install.sh` for the distro package on Linux. It runs that installer only after you agree and pass `--apply-install`. `--yes` does not install Edge and does not open a window. `--open-accounts` is what opens the windows so you can sign in yourself. The model you picked writes how each account is read and how a draft is filled. `send` stays false. `hailports accounts tick` reads page text you supply. It does not run model-written script.

```sh
hailports doctor
hailports chat
hailports serve
```

Add `--model tiny` for a plumbing-sized GGUF, `small` under 8 GB, `balanced` for a 7B text model, or `vision` for MiniCPM-V 4.7 when you have about 20 GB and Metal or CUDA. On those machines `auto` also picks MiniCPM-V 4.7, because it is the portable llama.cpp build the installer can download anywhere; the installer does not set up Splash yet. The reference Mac mini ran Qwen3.6-35B-A3B on the Splash engine (64K context, vision, about 72 tokens/s median on real traffic) when it was measured on 2026-11-19; see [MODEL.md](MODEL.md) for that setup and the before/after numbers.

Copy `config.example.yaml` if you want to edit by hand. Leave the token fields as `CHANGE_ME`. Put real tokens in the environment names from `.env.example`. A value in the yaml file is ignored.

## Per system

### macOS

```sh
python3 -m pip install --user .
hailports setup
```

Apple silicon and Intel both use a Metal llama.cpp build when you compile, or the matching macOS tarball when you download. Services are launchd agents. The label is whatever you type at the prompt (default `com.hailports.darwin`). iMessage is optional and stays off unless you pass `--modules` including `imessage`. The model listens on 127.0.0.1.

### Windows

```powershell
py -m pip install --user .
hailports setup
```

CPU, CUDA, Vulkan, or ROCm zip from the llama.cpp releases. The installer writes a Task Scheduler XML in UTF-8. You can point NSSM at the same `llama-server` command if you would rather have a service. Auto-heal calls `schtasks /Run` for that task name. It does not kill processes by image name. The model listens on 127.0.0.1.

### Linux

```sh
python3 -m pip install --user .
hailports setup
```

Ubuntu, Debian, Fedora, and Arch share the detection path. A user systemd unit is the service. If `systemctl --user` is not available, the unit file is still written and you can start `llama-server` in the foreground with the command the installer prints. Auto-heal uses `systemctl --user restart` and only when the stored process id is still the one the service owns. The model listens on 127.0.0.1.

## Commands

`hailports --help` lists them. Each command has its own `--help`.

- `setup` guided install
- `doctor` test the current mode
- `mode` show or switch local, hybrid, or api
- `chat` a terminal chat. `reset` drops the thread. `--image` attaches a picture
- `serve` web chat on 127.0.0.1
- `brain` ingest, ingest-path, search, status, and ask
- `notes` the same note file: ingest, search, status, and ask
- `brain-add` and `brain-find` for a note without embeddings
- `display` setup, status, list, apply, add, watch, restore, and reflow
- `drafter` a draft from notes you pass in with `--source`
- `draft` queue one grounded draft
- `services` install, start, stop, restart, status, and logs, through the service manager only
- `plugins` list, enable, and configure. Tokens are refused on the command line
- `ask` questions, including setup questions once a model or API is configured
- `idle` run one useful job
- `alerts` probe a login URL and write a local outbox
- `health` short reachability check
- `story` a story card
- `now` the focus list
- `learn` save a correction
- `sprint` pack a backlog into focus blocks
- `guard` refuse a duplicate card
- `block` write an `.ics` focus block
- `imessage` macOS poll hint, or a model reply
- `update` and `uninstall`

## Tests

```sh
python -m compileall -q hailports hailports_setup setup.py
python -m pytest -q
python -m hailports setup --dry-run --non-interactive --target-os linux
python -m hailports setup --dry-run --non-interactive --target-os darwin
python -m hailports setup --dry-run --non-interactive --target-os windows
```

`--target-os` simulates another system when you are not on it.

## Display and the phone keyboard

`hailports display` writes a HiDPI override (1x flag 1, 2x flag 9, tail `0x200000`), lists Mac 16:10, 16:9, and 4:3 sizes plus iPad native grids, and matches a viewer to a size. An iPad name selects the 13-inch panel at 1376x1032. An iPhone name selects 768x1024. A Mac name selects 16:10 (1680x1050). Anything else leaves the desktop alone.

Tailscale is optional. Pass a whois result you already have. Otherwise use the hostname, a VNC peer name, reverse DNS, mDNS, Screens, or Luna. The tool does not require the tailscale command.

`hailports display reflow` is the phone keyboard inset. It changes yabai's global bottom padding only when a fresh session file says `mobile_connected=1` and `mobile_profile=iphone`, and the focused display is 768x1024. The window bottom is y=761 and the padding is 202. Missing or stale state does nothing. See [DISPLAY.md](DISPLAY.md).

Installing an override needs administrator rights once, then a logout or a display unplug/replug. Do not kill the window server. yabai needs its accessibility permission before the padding can change.

## Chat windows and idle

`hailports/chat_window.py` holds three pure helpers for a local chat CLI. `resolve_relative_window` turns a time phrase into dates, with "today" taken in the configured zone (default America/Chicago, never UTC). "last week", "this last week", "the last week", "past week" and "this past week" mean the last 7 days, today-6 through today. "past N days" means today-(N-1) through today. "this week" runs Monday through today. "previous week", "the week before", "week before last" and "N weeks ago" stay calendar weeks, Monday to Sunday. Each result has a label with both dates, such as `last 7 days (2026-11-16 to 2026-11-22)`, so an answer can say which days it covered. `strip_leading_punct` drops stray punctuation at the start of a reply and keeps list markers, headings and code fences. `should_idle_quit` lets an idle prompt quit only when queued draft work is waiting and nothing is typed. If the queue state is unknown, the session stays. The same module keeps a period answer consistent: `window_bounds` and `window_span` give every block of a prompt the same window, and the span names the last day, not the day after. `parse_flight_legs` dates each flight leg by the flight, not by when the mail arrived, and `is_cancellation` marks cancelled or refunded itineraries. `reconcile_trip` checks the trip against calendar events that have a place. Travel records can show where you were but not how a meeting was attended, so nothing is marked remote. When an event elsewhere comes after the trip home, the result carries a `conflict` (home date vs the calendar dates) and says attendance or location needs confirmation; an unconfirmed trip home never stretches the dates to the calendar. `trip_lead` gives one sentence that keeps the travel range and the calendar range apart. `cap_bullets` keeps an answer to its lead plus a set number of bullets and drops a half-written last line. `person_summary` writes "name, what it was about" instead of a message count. `stale_note` closes the answer with one line saying when a stale source last synced. Tests are in `tests/test_chat_window.py` and `tests/test_chat_window_consistency.py`.

`hailports/self_consistency.py` is an opt-in self-check for high-stakes chat answers. It is off by default. When it is on, the chat CLI sends the same packed prompt 2 more times, one after another (not in parallel), at temperature 0.5, then compares the hard facts across the 3 answers with plain regexes: dates, weekdays, times, counts, amounts, places and names. No extra model call and no hosted API is used for the compare. A fact at least one other run states, and none contradicts, is kept as is. A fact the other runs do not back up is never guessed or voted in: it is marked `(unsure)` in the first answer, and one closing line lists it, for example `unsure: Lakeport vs (no location); 12 pull requests vs 3 pull requests`. The visible answer is always the first, normal-temperature run; no blended answer is written. If an extra run fails, the answer says how many runs came back and nothing retries. `gate(question, trigger=..., env=...)` decides when to run: `L_SELFCONSISTENCY=0` turns it off and beats everything; a per-question trigger (a `--selfcons` flag or `/selfcons` command in the CLI) runs it for that question; `L_SELFCONSISTENCY=1` or a flag file turns it on for high-stakes questions only. `is_high_stakes` covers recaps ("what happened"), questions about dates, places or counts, and reply drafts. Casual chat like "hello" stays one sample. The cost is roughly one extra decode per run, a few seconds each when the prompt cache is warm. Tests are in `tests/test_self_consistency.py`.

`hailports/rules_gate.py` (shim `contrib/rules_gate/rules-gate`) is a regression gate for rules, lessons and agent-instruction files. Before an edit lands, it replays a fixed set of past questions with deterministic checks (contains, regex, length, json path) under the old rules and under the new rules, and sorts every check into working, broke, helped or never-solved. The edit is written only if it helps strictly more checks than it breaks; a tie or 0/0 is rejected. Rules that keep checks passing are locked: an edit that deletes one gets the rule re-added with an "only if <condition>" qualifier instead, or is rejected when no condition is known. Rejected edits go to `rejected.jsonl` and are refused on sight next time. If the local model is down the edit is queued in `pending/` (exit 5) and the file is not touched. Commands: `rules-gate baseline [--offline|--live]`, `check --old --new`, `apply --target --new|--stdin`, `drain`, `status`. `learning.write_runbook()` can route through it, and the job harness refuses green when a gated file in scope changed without an accept receipt. Live chat never waits on it. A generic replay set is in `tests/fixtures/rules_gate_replay.json`; tests are in `tests/test_rules_gate.py`.

## Local bridges

Chat bridges (Telegram, Signal, Matrix) stay stubs. `hailports/local_bridges/` is the loopback session fabric: a mail draft bridge, a meetings bridge, a tracker bridge, and a browser CDP session. Drafts are saved. There is no send path. Unconfigured entries stay off. Health probes, idle recycle, and exact-pid restart are in that package. See [LOCAL_BRIDGES.md](LOCAL_BRIDGES.md).

## Notes brain

`hailports notes` and `hailports brain` share one note file. `brain ask` searches with BM25 and local vectors, fuses them with reciprocal rank (`via: hybrid`), and can add a 2-hop graph (`via: graph`). The HTTP surface is `GET` or `POST /v1/ask` with `q`, `scope`, `k`, and `graph`. It binds to loopback unless you explicitly allow an overlay address. A token is optional. Questions about passwords, seed phrases, one-time codes, private keys, or legal and finance folders are refused, and chunks on those paths are dropped. See [BRAIN.md](BRAIN.md).

## Session keepers

`contrib/session_keepers/` has reference scripts that keep a Zoom web Team Chat or Outlook on the web session readable in a Chrome driven over CDP. A watchdog checks the page every 180 seconds. It tells signed in apart from signed out, an SSO error, or a chat list with no rows. After three bad checks it tries one fix inside the same tab, and then sends a single login-link alert. A browser keeper relaunches Chrome only after three failed probes in a row, runs it with `--disable-http2`, and then a post-launch hook restores the saved sign-in and expands the chat list. They are not installed by `hailports setup`. See `contrib/session_keepers/README.md`.

## More

- Feature map: [INVENTORY.md](../INVENTORY.md)
- Session keepers: `contrib/session_keepers/README.md`
- Reference model and the Metal build: [MODEL.md](MODEL.md)
- License: [LICENSE](../LICENSE) (MIT)
- Contributing: [CONTRIBUTING.md](../CONTRIBUTING.md)
- Security: [SECURITY.md](../SECURITY.md)
- Sponsor link: `.github/FUNDING.yml` is a placeholder until a real URL exists
