<p align="center">
  <img src="docs/img/hero.svg" alt="hailports: get more AI out of the computer you already have. Work goes to free local AI first, then to a paid AI only if needed." width="100%">
</p>

# hailports

**A work assistant that runs on your own computer.** It uses free local AI first and sends a job to a paid AI only when it needs to.

We call the idea **micro-maxxing**: getting the most AI out of the computer you already have.

- **Start for $0.** Run a free model on your own machine.
- **Bring your own paid AI if you want one.** OpenAI, Anthropic, Google, xAI, OpenRouter, Groq, Together, or anything OpenAI-compatible.
- **Ask your own notes.** It searches your files, and holds any draft line it cannot trace to a source.
- **Yours.** Open source, MIT license, no telemetry. In local mode, nothing goes to a hosted model.

[Try it](#try-it) · [What works today](#what-works-today) · [Master design](docs/DESIGN.md) · [Full reference](docs/REFERENCE.md)

## How it works

```mermaid
flowchart LR
  you[You ask] --> router{Can local<br/>handle it?}
  notes[Your notes] --> router
  router -->|yes| local[Local AI<br/>free]
  router -->|no| paid[Paid AI<br/>short packet only]
  local --> answer[Answer]
  paid --> answer
```

Pick one of 3 modes in setup, and switch any time with `hailports mode`.

| Mode | What it does | Good for |
| --- | --- | --- |
| `local` | Everything runs on your computer | $0 and private |
| `hybrid` | Local does the reading and drafting, paid AI gets the hard parts | A computer that can run a model, plus a key |
| `api` | Paid AI only, no model download | A small or older computer |

Paid AI is off until you set a monthly limit. hailports checks the limit before each paid call and stops when it is reached.

## Try it

This is an early version. **No terminal, no Python, no git.**

1. Download the file for your computer from the [latest release](https://github.com/hailports/StackMini/releases/latest): `mac`, `windows` or `linux`.
2. Unzip it, then open **Start hailports**.
3. A page opens in your browser. Pick free, paid or both, and ask it something.

Setup shows the size of every big download and asks first. Keys go in your computer's own password store.

**Your computer may warn you.** The starter is not signed yet. On a Mac, try to open it once, then go to System Settings, Privacy & Security, and choose **Open Anyway**. On Windows, choose **More info**, then **Run anyway**. Only do this for a file you downloaded from this page.

**Want it gone?** Open Settings on the page and choose Remove hailports. It stops everything it started.

<details>
<summary>Prefer the terminal?</summary>

You need git and Python 3.10 or newer.

```sh
git clone https://github.com/hailports/StackMini.git
cd StackMini
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
hailports setup --dry-run --non-interactive   # shows the plan, changes nothing
hailports setup
hailports chat
```

On Windows, use `py -m venv .venv` and `.venv\Scripts\activate` for the two `venv` lines.

</details>

## Full auto

Turn it on once, and it works without asking about each thing:

- **Mail:** answers messages sent to you, using only what you told it. Replies go only to the person who wrote, after a 2 minute window to undo.
- **Files:** drop a text file in its folder and get a short note back.
- **Not sure?** It sets the item aside with a reason instead of guessing.
- **Limits:** at most 10 mails an hour and 3 a day to one person. Text inside a mail or file cannot change what it may do.
- **Rather approve first?** Tick one box and each reply waits for your OK. Pause stops everything with one click.

Works with Gmail, iCloud and most mail services that allow an app password. Outlook.com and Hotmail do not work yet.

## What works today

| | Status |
| --- | --- |
| Start file with its own setup page, no terminal | Works in tests on Mac, Windows and Linux |
| Local, hybrid and paid-only modes | Works |
| Monthly spending limit, checked before each paid call | Works |
| Setup helper that explains a problem and tries the fix | Works |
| Full auto for mail and files | Works in tests, 7-day run in progress |
| Remove everything from the page | Works in tests on Mac, Windows and Linux |
| Chat, notes search, drafts that hold any line without a source | Works |
| Several paid AIs in one setup | Terminal setup only |
| Calendar and chat apps in full auto | Planned |
| Tune-up: find what is slowing your local AI | Being built |

**What "works in tests" means:** automated checks on fresh computers, with a tiny test model, a stand-in paid AI and test mail accounts. Daily use has only been on one 24 GB M4 Mac mini. We have not yet watched someone new to all this do the setup alone, so we do not call it ready for everyone.

## Real numbers

From that Mac mini, on real work, measured 2026-11-19:

| | Before | After changing the model and engine |
| --- | --- | --- |
| Typical speed | 45.9 tokens a second | **71.9 tokens a second** |
| Longest text it could take | 16,384 tokens | **65,536 tokens** |

Same computer, same day, no new hardware. The setup, the test and the limits are in [docs/MODEL.md](docs/MODEL.md). The installer does not set up that engine for you yet.

## Where this is going

The goal is an assistant anyone can install, connect to the AIs they have, and leave running, on more than mail and files.

The [master design](docs/DESIGN.md) has the whole plan: how it picks an AI, how full auto stays safe, the build order, and the tests it must pass before we call it ready.

## Help out

The most useful thing right now is trying it on a computer we do not have. [Open an issue](https://github.com/hailports/StackMini/issues/new) with your system, memory, and where it got stuck. Leave out keys and private details.

Want to change the code? Start with [CONTRIBUTING.md](CONTRIBUTING.md).

## Docs

| | |
| --- | --- |
| [Master design](docs/DESIGN.md) | The whole plan and what is done |
| [Full reference](docs/REFERENCE.md) | Every command, setting and system |
| [Models and speed](docs/MODEL.md) | Test setup and results |
| [Notes search](docs/BRAIN.md) | How it finds things in your files |
| [Feature map](INVENTORY.md) | Which file does what |
| [Security](SECURITY.md) | What is protected and how to report a problem |

MIT license. See [LICENSE](LICENSE).
