#!/usr/bin/env python3
"""Add this release to the public paisty changelog feed (updates/changelog.json in R2).

The paisty-release workflow runs this after the app is published. paisty.com/changelog and
paisty.com/changelog.json read the feed, so a release shows up on the site with no manual step.

Notes come from the commits since the previous published release that touch the app paths:
  - a commit with `Release-note: <text>` lines contributes exactly those lines (public wording);
  - `Release-note: none` hides a commit from the changelog;
  - otherwise the commit subject is used, unless it is internal housekeeping.
A line that matches the leak patterns (LEAK_PATTERNS env, same secret as the leak gate) is dropped.
A release with no public note gets no entry.

Usage: paisty_release_notes.py --in feed.json --out feed.json --version 1.1.236 --build 2360 [--repo .]
"""
import argparse
import json
import os
import re
import subprocess
import sys

APP_PATHS = [
    "contrib/clip", "hailports/clip", "hailports/llm.py", "hailports/config.py",
    "hailports/chat_badge.py", "hailports/promptui.py", "hailports/__init__.py",
]
MAX_ENTRIES = 300
INTERNAL = re.compile(
    r"^(hailports sync\b|paisty release\b|merge (pull request|branch)\b|release[- ]?notes?\b|chore\b|ci\b|(docs?|tests?|refactor|style)\b[:(]|.*\bprivate name\b)", re.I)


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def tidy(subject):
    s = re.sub(r"^paisty( setup)?:\s*", lambda m: "Setup: " if m.group(1) else "", subject.strip(), flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    s = s[0].upper() + s[1:]
    return s if s[-1] in ".!?" else s + "."


def commit_notes(subject, body):
    """Return the public lines one commit contributes."""
    marks = re.findall(r"(?mi)^release-notes?:[ \t]*(.+)$", body)
    if marks:
        if any(m.strip().lower() == "none" for m in marks):
            return []
        return [tidy(m) for m in marks if m.strip()]
    if INTERNAL.match(subject.strip()):
        return []
    line = tidy(subject)
    return [line] if line else []


def collect(repo, prev_sha, paths):
    rng = []
    if prev_sha:
        ok = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", prev_sha, "HEAD"]).returncode == 0
        if ok:
            rng = [f"{prev_sha}..HEAD"]
    if not rng:
        # No earlier release to measure from (first run, or the history was rewritten): publish nothing
        # rather than guess which old commit this release is about.
        return []
    args = ["log", "--first-parent", "--reverse", "--format=%H%x1f%s%x1f%b%x1e", *rng, "--", *paths]
    out = git(repo, *args)
    notes = []
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec.strip():
            continue
        _, subject, body = (rec.split("\x1f") + ["", ""])[:3]
        for line in commit_notes(subject, body):
            if line not in notes:
                notes.append(line)
    return notes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--build", required=True, type=int)
    ap.add_argument("--repo", default=".")
    a = ap.parse_args(argv)

    try:
        feed = json.load(open(a.src))
    except (OSError, ValueError):
        feed = {}
    entries = [e for e in feed.get("entries", []) if isinstance(e, dict)]
    json.dump({"entries": entries}, open(a.out, "w"), indent=1)  # always leave a valid file

    if a.version.count(".") != 2:  # 1.1.N.R is a rebuild of the same code: no new entry
        print("rebuild: no changelog entry")
        return 0
    if any(e.get("build") == a.build for e in entries):
        print(f"build {a.build} already in the feed")
        return 0

    head = git(a.repo, "rev-parse", "HEAD").strip()
    prev = next((e.get("sha_full") for e in sorted(entries, key=lambda e: -e.get("build", 0)) if e.get("sha_full")), None)
    notes = collect(a.repo, prev, APP_PATHS)

    pat = os.environ.get("LEAK_PATTERNS", "").strip()
    if pat:
        rx = re.compile("|".join(f"(?:{p})" for p in pat.splitlines() if p.strip()), re.I)
        kept = [n for n in notes if not rx.search(n)]
        if len(kept) != len(notes):
            print(f"::warning::{len(notes) - len(kept)} changelog line(s) dropped by the leak patterns")
        notes = kept

    if not notes:
        print("no public notes for this release: no changelog entry")
        # remember where we stopped so the next release does not re-read these commits
        entries.append({"version": a.version, "build": a.build, "date": git(a.repo, "log", "-1", "--format=%cs").strip(),
                        "sha_full": head, "notes": [], "hidden": True})
    else:
        entries.append({"version": a.version, "build": a.build, "date": git(a.repo, "log", "-1", "--format=%cs").strip(),
                        "sha_full": head, "notes": notes})
    entries = sorted(entries, key=lambda e: -e.get("build", 0))[:MAX_ENTRIES]
    json.dump({"entries": entries}, open(a.out, "w"), indent=1)
    print(f"changelog: {a.version} with {len(notes)} note(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
