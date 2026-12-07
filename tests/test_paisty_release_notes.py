import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "paisty_release_notes.py"


def run(repo, src, out, version, build, env=None):
    import os
    e = dict(os.environ, **(env or {}))
    return subprocess.run([sys.executable, str(SCRIPT), "--in", str(src), "--out", str(out), "--version", version,
                           "--build", str(build), "--repo", str(repo)], capture_output=True, text=True, env=e)


def commit(repo, path, msg):
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(msg)
    subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", msg], check=True)


def repo_with(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def seed(tmp_path, repo):
    """A feed that already has the release at the repo's current HEAD (the normal state)."""
    sha = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    src = tmp_path / "in.json"
    src.write_text(json.dumps({"entries": [{"version": "1.1.0", "build": 1, "date": "2026-01-01", "sha_full": sha, "notes": ["Base."]}]}))
    return src


def test_subject_note_and_prefix_and_internal_skip(tmp_path):
    repo = repo_with(tmp_path)
    commit(repo, "contrib/clip/base.txt", "base")
    src, out = seed(tmp_path, repo), tmp_path / "out.json"
    commit(repo, "contrib/clip/a.txt", "paisty: draft Zoom chats from OCR")
    commit(repo, "contrib/clip/b.txt", "HailPorts Sync the Mac app.")
    r = run(repo, src, out, "1.1.2", 20)
    assert r.returncode == 0, r.stderr
    e = json.loads(out.read_text())["entries"]
    assert e[0]["notes"] == ["Draft Zoom chats from OCR."]
    assert e[0]["build"] == 20


def test_release_note_trailer_overrides_and_none_hides(tmp_path):
    repo = repo_with(tmp_path)
    commit(repo, "contrib/clip/base.txt", "base")
    src, out = seed(tmp_path, repo), tmp_path / "out.json"
    commit(repo, "contrib/clip/a.txt", "wip\n\nRelease-note: Drafts keep your edits\nRelease-note: Paste works in Stage Manager")
    commit(repo, "contrib/clip/b.txt", "refactor\n\nRelease-note: none")
    run(repo, src, out, "1.1.3", 30)
    e = json.loads(out.read_text())["entries"][0]
    assert e["notes"] == ["Drafts keep your edits.", "Paste works in Stage Manager."]


def test_only_commits_since_previous_release_and_idempotent(tmp_path):
    repo = repo_with(tmp_path)
    commit(repo, "contrib/clip/a.txt", "paisty: first")
    src, out = tmp_path / "in.json", tmp_path / "out.json"
    run(repo, src, out, "1.1.1", 10)
    commit(repo, "contrib/clip/b.txt", "paisty: second")
    commit(repo, "docs/x.txt", "docs only")
    run(repo, out, out, "1.1.3", 30)
    entries = json.loads(out.read_text())["entries"]
    assert [e["build"] for e in entries] == [30, 10]
    assert entries[0]["notes"] == ["Second."]
    run(repo, out, out, "1.1.3", 30)  # same build again changes nothing
    assert len(json.loads(out.read_text())["entries"]) == 2


def test_rebuild_and_leak_patterns(tmp_path):
    repo = repo_with(tmp_path)
    commit(repo, "contrib/clip/a.txt", "paisty: secretword in subject")
    src, out = tmp_path / "in.json", tmp_path / "out.json"
    run(repo, src, out, "1.1.1.1", 11)
    assert json.loads(out.read_text())["entries"] == []
    run(repo, src, out, "1.1.1", 10, env={"LEAK_PATTERNS": "secretword"})
    e = json.loads(out.read_text())["entries"][0]
    assert e["notes"] == [] and e.get("hidden")


def test_first_run_with_no_feed_publishes_no_note(tmp_path):
    repo = repo_with(tmp_path)
    commit(repo, "contrib/clip/a.txt", "paisty: an old change")
    src, out = tmp_path / "in.json", tmp_path / "out.json"
    run(repo, src, out, "1.1.1", 10)
    e = json.loads(out.read_text())["entries"][0]
    assert e["notes"] == [] and e.get("hidden") and e["sha_full"]
    commit(repo, "contrib/clip/b.txt", "paisty: new change")
    run(repo, out, out, "1.1.2", 20)
    assert json.loads(out.read_text())["entries"][0]["notes"] == ["New change."]
