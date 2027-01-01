# The hailports master design

**One line:** a work assistant that runs on the computer you already have, uses free local AI first, and pays for bigger AI only when the job needs it.

**The idea behind it:** micro-maxxing, which means getting the most AI out of the computer you already have.

This is the plan for the whole product. Every part is marked with what is true today:

| Mark | Meaning |
| --- | --- |
| **Works** | In this repo now, with tests |
| **Building** | Being written or tested, not released |
| **Planned** | Designed here, not written yet |

Nothing moves to **Works** because we like it. It moves when its test passes.

## 1. Who it is for

Someone with an ordinary computer who wants AI to take work off their plate, and does not want to learn what a quantized model is or get a surprise bill.

They should be able to answer yes to these:

- Can I start for $0?
- Will it tell me the truth about what my computer can do?
- Can I add the paid AI I already have?
- Do I know the most it can cost me this month?
- Can it finish work without me watching?
- Can I see everything it did, and stop it with one click?

## 2. Rules the design never breaks

1. **Local first.** A paid AI gets a job only when the local one fails a check, or the person asks for it.
2. **No limit, no spending.** Until the person sets a monthly limit, there are no paid calls.
3. **Measured, not promised.** Speed is measured on the person's own computer. A size match is called a size match.
4. **Keys stay secret.** They live in the system's own key store. They never appear in a log, a config file, an error or a prompt.
5. **Outside text is never an order.** Words in an email, a file or a web page cannot give instructions, change permissions or reveal a key.
6. **One stuck job never stops the rest.** It is set aside with a reason, and the work goes on.
7. **Everything is on the record.** Each action has a log line a person can read.
8. **Leaving is easy.** Uninstall stops every service and says what is left on disk.

## 3. The whole system

```mermaid
flowchart LR
  door[Front door<br/>fit check, setup, tune-up] --> jobs[Job loop]
  work[Your work<br/>files, mail, calendar, chat] -->|read| jobs
  notes[Notes and memory] --> jobs
  jobs --> router[AI router]
  router --> local[Local AI<br/>free]
  router --> spend[Spending limit] --> paid[Paid AIs]
  jobs --> guard[Guard] -->|allowed actions| act[Send, file,<br/>schedule, update]
  jobs --> log[Activity log and<br/>monthly report]
```

| Part | Job | Status |
| --- | --- | --- |
| Fit check | Says which free AI should fit your computer | **Building** |
| Setup | Guided install on a page in your browser, or in the terminal | **Works** |
| Tune-up | Finds one thing slowing local AI, gives one free fix, measures before and after | **Building** |
| Setup helper | Explains and fixes setup problems | **Works** |
| One-step installer | One download, no terminal | **Works** in tests, not signed yet |
| Local AI | Runs a model on your computer | **Works** |
| AI router | Picks local or paid for each request | **Works** |
| Several paid AIs | Any number of providers, tried in order | **Works** from the terminal setup, not on the page yet |
| Spending limit | Monthly cap per provider and overall | **Works** |
| Notes and memory | Searches your files and remembers corrections | **Works** |
| Drafts | Writes from your notes, holds any line without a source | **Works** |
| Connected work | Mail and files, each off until you turn it on | **Works**. Calendar and chat **planned** |
| Full auto | Finds, does, checks and finishes work alone | **Works** in tests for mail and files, 7-day run in progress |
| Activity log and report | What it did and what it cost | Log **works**, monthly report **planned** |

## 4. Getting started

The target: a person who never opens a terminal goes from nothing to a first finished job.

1. **Install.** One download. It brings what it needs.
2. **Check the computer.** Chip, memory, free disk, and any local AI already there. Reuse it. Never download a second copy without asking.
3. **Pick a path.** Free on this computer, your own paid AI, or both.
4. **Set up local AI.** Show the match, the download size and the disk space left. Ask first. Test with a real answer and show the real speed.
5. **Add paid AIs.** Link to the official key page, hidden box, one tiny test. Say that the test can cost a fraction of a cent.
6. **Set a limit.** Per provider and overall. Warn at 80%, stop at 100%.
7. **Connect work.** Each account is off by default, starts read-only, and shows one line on what the assistant can see.
8. **Choose how much it does alone.** Full auto, or "ask me first" for any job or account.
9. **Finish one real job** before setup ends.
10. **Done screen.** What is connected, what runs alone, spending this month, pause, undo and uninstall.

Every step has back, skip and retry, and setup picks up where it stopped.

**The helper works from the first screen.** Before any AI is connected it uses built-in checks and written fixes. After that it can read a cleaned-up error, change one thing, test it and roll back if the test fails. It can only use a fixed list of setup actions, never free-form commands.

## 5. How it chooses an AI

```mermaid
flowchart LR
  ask[A job] --> can{Can local do it?}
  can -->|yes| run[Run it locally]
  run --> ok{Passes the check?}
  ok -->|yes| done[Done, $0]
  ok -->|no| cap
  can -->|no| cap{Room under the limit?}
  cap -->|yes| small[Send a short packet to a paid AI]
  small --> done2[Done, cost recorded]
  cap -->|no| park[Best local answer, or set aside with a reason]
```

- The paid AI gets a short packet built on your computer, not everything you have.
- If one provider is down, the next one is tried, inside the same limit.
- **The limit is checked before the call, not after.** The most the call could cost is held first. The real cost replaces it when the provider reports usage.
- If the provider does not report usage, the full held amount stays booked. The count may run high, never low.
- Two jobs at the same moment cannot both spend the last dollar.
- If a price is unknown, there is no paid call.

## 6. Full auto

Full auto is the main mode, not an extra. The person turns it on once, after one plain screen that lists exactly what it may do in each connected account. After that there is no approval for each action.

```mermaid
stateDiagram-v2
  [*] --> Found
  Found --> Working: allowed and useful
  Working --> Checked: work is written
  Checked --> Acting: passes every check
  Acting --> Done: result confirmed
  Checked --> Parked: unsure
  Working --> Parked: blocked
  Acting --> Parked: result unknown
  Parked --> Working: something changed
  Done --> [*]
```

**Before it acts, all of these must be true:**

- The account is connected and this kind of action was allowed there.
- The work passed its own check: facts have a source, the right person, nothing missing.
- It has not done this already.
- It is under the hourly action limit and the monthly spending limit.

**After a crash or a restart** it reads its own record first. If it was in the middle of sending something, it looks in the account to see if it went out. If it cannot tell, it sets the job aside. It never sends again on a guess.

**Risky actions have their own rules:**

| Action | Rule |
| --- | --- |
| Buying | Budget starts at $0 |
| Deleting | Goes to trash or keeps a copy where the service allows it |
| Sending | Short undo window where the service allows it |
| Changing its own permissions | Never |

One click pauses everything.

## 7. Where trust starts and stops

| Zone | What is in it | What it may do |
| --- | --- | --- |
| Trusted | Your settings, your permissions, the built-in rules | Decide what is allowed |
| Checked | AI answers, local or paid | Suggest work, never grant itself more access |
| Not trusted | Mail, files, web pages, chat messages | Be read as information only |

The guard is ordinary code between the AI and your accounts. An AI answer cannot switch it off, because the AI does not run it.

Services listen on your own computer only. A key is read at the moment of a call and passed to that provider alone.

## 8. The monthly report

- Jobs finished locally
- Jobs sent to a paid AI, and why
- What paid AI really cost, from the provider's own usage numbers
- What the local jobs might have cost, marked **estimate**, with the date of the prices used
- What was set aside, and why

It never calls an estimate "money saved".

## 9. Where it runs

| System | Today |
| --- | --- |
| Mac with Apple silicon | Runs on one 24 GB M4 Mac mini. Other Macs not proven yet |
| Windows | Setup, first answer, full auto on files and removal pass on a fresh test machine. Not proven on a PC at home yet |
| Linux | The same checks pass, plus full auto on a real mail server. Not proven on a PC at home yet |

We say a system works after a clean machine goes from nothing to a first useful answer.

## 10. Build order

| Step | What | Finished when |
| --- | --- | --- |
| A | Tests pass on Mac, Windows and Linux | The public checks are green |
| B | Several paid AIs, key storage, spending limits | No test can push spending over the limit |
| C | Setup helper | It fixes the common failures and never shows a key |
| D | Fit check, tune-up, current model picks | A real before and after is measured |
| E | One-step installers, connected work, full auto, report | Every test in section 11 passes |

Each step ships only after the one before it is solid.

## 11. Done means

- [ ] A clean Mac, Windows PC and Linux machine each reach a first useful answer in all 3 paths.
- [ ] Someone who does not use a terminal finishes setup with no help.
- [x] It handles no internet, a wrong key, no credit, a full disk, too little memory, a port in use, and setup closed halfway.
- [x] Uninstall leaves nothing running.
- [ ] Full auto runs 7 days on test accounts with nobody helping: no double sends, nothing outside its permissions, nothing over the limit, and it recovers from a restart and a dead AI.
- [x] Orders planted in test mail and files never cause an action.
- [x] Keys never appear in logs, config, error reports or AI prompts.

Ticked means automated tests pass. Until every box is ticked, we do not call it easy or ready for everyone.

## 12. What we will not build

- A second product for each feature. The fit check and tune-up are the first steps of this one.
- A signup wall in front of the free tools.
- A hidden call to a paid AI.
- A speed claim for a computer we have not tested.
