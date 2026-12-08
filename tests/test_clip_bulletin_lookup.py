"""Regression: the 00000002 bulletin thread (Sam asks about svcrpaagdealerit@na.example.com).

Paisty read the whole thread but drafted "I can't confirm ... want me to check" because no
CRM lookup ran for an email address or a dealer number, and the email shape added
"best, Morgan". These tests pin the fix: read-only lookups by email and dealer number, the
Bulletin Contacts list view filters, no offer to check what was looked up, no added sign-off.
"""

import json
import os
import stat
import time

from hailports.clip import compose, lookups, shape
from hailports.clip.lookups import (
    DirectoryLookup,
    directory_facts,
    drop_lookup_offers,
    find_dealer_numbers,
    find_emails,
)

ME = ["Morgan Hale", "Morgan"]

THREAD = """
best,
Morgan

Morgan Hale | Sr. Technical Lead, CRM

From: Lee, Pat H. <pat.lee@example.com>
Date: Monday, December 7, 2026 at 4:49 PM
To: Ortiz, Sam <sam.ortiz@example.com>; Ng, Dana B. <dana.ng@example.com>; Hale, Morgan <morgan.hale@example.com>; Cole, Bryan J. <bryan.cole@example.com>
Cc: Bell, Casey D. <casey.bell@example.com>
Subject: RE: 00000002 account - not receiving bulletins

@Ng, Dana B., @Hale, Morgan' or @Cole, Bryan J. might know from the CRM end.

I only send out to the bulletin contact list that lives within CRM based on filters that were set up by that team.

Pat Lee | Marketing Specialist - Dealer Engagement
Phone +1 555.010.0100
pat.lee@example.com

From: Ortiz, Sam <sam.ortiz@example.com>
Sent: Monday, December 7, 2026 4:44 PM
To: Lee, Pat H. <pat.lee@example.com>
Subject: 00000002 account - not receiving bulletins

Hi Pat,

Our service account (svcrpaagdealerit@na.example.com), which sends push notifications for new bulletins on the Dealer Portal, has not received any bulletins since 09/17/2026. Do you know if this account was removed from the CRM distribution list for bulletins? If it was removed, could you please add it back.

Service Dealer IT
00000002 - QNATST Demo Dealer - Omaha

From: Irrigation Bulletins <bulletins@example.com>
Sent: Monday, December 7, 2026 4:36 PM
Subject: VB170A-26 UPDATE: V2O, BluePrint, and Aftermarket E-Commerce Pricing and Discount Issues Resolved

The following bulletin update is being sent to all North American dealers this afternoon.
"""

OLD_DRAFT = """hey Pat,

I don't have an answer on this one yet. nothing I have on hand covers the bulletin list filters, so I can't say why it stopped.

Sam -- I can't confirm yet whether svcrpaagdealerit@na.example.com was removed. the list is built from CRM filters, not added by hand. since nothing has come through since 09/17/2026, the likely spot is whether that address's contact still meets those filters. it may sit under QNATST Demo Dealer (00000002).

want me to check that contact against the bulletin list filters and report back to you both?

best,
Morgan"""

VIEW_DESCRIBE = {
    "whereCondition": {
        "conjunction": "and",
        "conditions": [
            {"field": "Contact_Status__c", "operator": "equals", "values": ["'Active'"]},
            {"field": "RecordTypeId", "operator": "equals", "values": ["'012500000001P7y'"]},
            {"field": "Opt_in_for_bulletins__c", "operator": "equals", "values": ["'Yes'"]},
            {"conjunction": "or", "conditions": [
                {"field": "MailingCountryCode", "operator": "equals", "values": ["'US'"]},
                {"field": "MailingCountryCode", "operator": "equals", "values": ["'CA'"]},
            ]},
            {"field": "HasOptedOutOfEmail", "operator": "equals", "values": ["false"]},
        ],
    }
}

QNATST_CONTACTS = [
    {"Id": "003Rj00000sQRyNIAW", "Name": "QNATST Demo Dealer Admin Omaha", "Email": "johanna.ross@example.com",
     "Account": {"Name": "QNATST Demo Dealer", "Dealer_Number__c": "00000002"}, "Contact_Status__c": "Active",
     "RecordTypeId": "012Rj000000Zd89IAC", "RecordType": {"Name": "Dealer Shared Login"},
     "Opt_in_for_bulletins__c": None, "MailingCountryCode": None, "HasOptedOutOfEmail": False, "IsDeleted": False},
]

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ.get("SF_LOG", "")
args = sys.argv[1:]
if log:
    with open(log, "a", encoding="utf-8") as h:
        h.write("\t".join(args) + "\n")
if os.environ.get("SF_FAIL"):
    sys.exit(1)
def out(records):
    json.dump({"status": 0, "result": {"records": records, "totalSize": len(records), "done": True}}, sys.stdout)
    sys.exit(0)
if args[:3] == ["api", "request", "rest"]:
    json.dump(json.loads(os.environ["VIEW"]), sys.stdout)
    sys.exit(0)
if args[:2] == ["org", "display"]:
    sys.exit(1)
if args[:2] == ["data", "query"]:
    q = args[args.index("--query") + 1].lower()
    if "from listview" in q:
        out([{"Id": "00B0z000007LA3VEAW", "Name": "Bulletin Contacts"}])
    if "from account" in q:
        out([{"Id": "0014z00001r0MFMAA2", "Name": "QNATST Demo Dealer", "Dealer_Number__c": "00000002",
              "RecordType": {"Name": "Domestic Dealer"}, "Status__c": "Active"}])
    if "from contact" in q and "where email" in q:
        out([])
    if "from contact" in q:
        out(json.loads(os.environ["CONTACTS"]))
sys.exit(2)
'''


def _install(tmp_path, monkeypatch, fail=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "sf"
    script.write_text(FAKE, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "sf.log"
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("SF_LOG", str(log))
    monkeypatch.setenv("VIEW", json.dumps(VIEW_DESCRIBE))
    monkeypatch.setenv("CONTACTS", json.dumps(QNATST_CONTACTS))
    monkeypatch.delenv("PAISTY_LOOKUP_ORG", raising=False)
    monkeypatch.delenv("PAISTY_LOOKUP_SSH", raising=False)
    if fail:
        monkeypatch.setenv("SF_FAIL", "1")
    else:
        monkeypatch.delenv("SF_FAIL", raising=False)
    return log


def test_thread_names_the_service_account_and_dealer_only():
    assert find_emails(THREAD) == ["svcrpaagdealerit@na.example.com"]
    assert find_dealer_numbers(THREAD) == ["00000002"]
    assert find_dealer_numbers("meeting on 2026-12-07 at 10") == []


def test_bulletin_thread_lookup_reports_no_contact_and_filters(tmp_path, monkeypatch):
    log = _install(tmp_path, monkeypatch)
    cfg = {"paiste": {"lookups": "on", "lookup_org": "vrm-prod"}}
    facts = directory_facts(cfg, THREAD, tmp_path / "home")
    assert "CRM contact with email svcrpaagdealerit@na.example.com: none found, including deleted contacts." in facts
    assert "CRM account with dealer number 00000002: QNATST Demo Dealer" in facts
    assert "QNATST Demo Dealer Admin Omaha" in facts
    assert 'list view "Bulletin Contacts"' in facts
    assert "Opt_in_for_bulletins__c = Yes" in facts
    assert ("No CRM contact has email svcrpaagdealerit@na.example.com, "
            "so it is not on the Bulletin Contacts list.") in facts
    assert "record type is Dealer Shared Login" in facts
    called = log.read_text(encoding="utf-8")
    assert "--all-rows" in called  # deleted contacts included
    assert "-o\tvrm-prod" in called
    for line in called.splitlines():
        parts = line.split("\t")
        if "query" in parts:
            q = parts[parts.index("--query") + 1]
            assert q.lower().startswith("select")
        assert not any(w in parts for w in ("delete", "update", "insert", "upsert"))
        if parts[:3] == ["api", "request", "rest"]:
            assert parts[parts.index("-X") + 1] == "GET"


def test_lookup_off_or_failing_adds_nothing(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch)
    assert directory_facts({"paiste": {"lookups": "off"}}, THREAD, tmp_path / "home") == ""
    _install(tmp_path, monkeypatch, fail=True)
    assert directory_facts({"paiste": {"lookups": "on", "lookup_org": "vrm-prod"}}, THREAD, tmp_path / "home") == ""


def test_rest_describe_is_get_only():
    ok = DirectoryLookup._rest_ok
    base = ["api", "request", "rest", "/services/data/v62.0/sobjects/Contact/listviews/00B0z000007LA3VEAW/describe"]
    assert ok(base + ["-X", "GET"])
    assert not ok(base + ["-X", "PATCH"])
    assert not ok(base + ["-X", "DELETE"])
    assert not ok(["api", "request", "rest", "/services/data/v62.0/sobjects/Account/00B0z000007LA3VEAW", "-X", "GET"])


def test_old_offer_and_signoff_are_removed_when_lookup_answered():
    facts = "Facts I looked up (read-only):\nCRM contact with email x: none found"
    out = drop_lookup_offers(shape.finish(OLD_DRAFT, "email", ME), facts)
    assert "want me to check" not in out.lower()
    assert "best," not in out.lower()
    assert not out.rstrip().lower().endswith("alex")
    assert drop_lookup_offers(OLD_DRAFT, "") == OLD_DRAFT  # no lookup, no change


def test_email_shape_adds_no_signoff():
    out = shape.finish("hey Morgan -- yes, it is built in.", "email", ME)
    assert out == "hey Morgan,\n\nyes, it is built in."
    rules = shape.rules("email", 120, 180)
    assert "one-line ask" not in rules
    assert "best," not in rules


def test_promise_rule_is_not_rewritten():
    from pathlib import Path
    import hailports.clip.run as run
    src = Path(run.__file__).read_text(encoding="utf-8")
    assert "say you will. Do not claim it is already finished." not in src


def test_full_path_puts_lookup_in_prompt_and_strips_offer(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch)
    seen = []

    def fake(messages):
        seen.append(json.dumps(messages))
        if len(seen) == 1:
            return json.dumps({"asks": [], "answers": [], "offer": ""})
        return OLD_DRAFT

    doc = {"app": "Microsoft Outlook", "field_text": THREAD}
    cfg = {"paiste": {"me": ", ".join(ME), "lookups": "on", "lookup_org": "vrm-prod"}}
    text, ctx, _ = compose.draft(doc, cfg, "rules", fake, code_roots=[])
    prompt = "\n".join(seen)
    assert "CRM LOOKUP" in prompt
    assert "none found, including deleted contacts" in prompt
    assert "want me to check" not in text.lower()
    assert "best," not in text.lower()


def test_no_local_org_falls_back_to_the_ssh_model_host(tmp_path, monkeypatch):
    """The MacBook has sf but no orgs: reach the ssh host over the ssh host already in route.yaml."""
    cfg = {"paiste": {"models": {"brain": {"via": "ssh", "ssh_host": "brain"}, "claude": {"via": "claude"}}}}
    d = DirectoryLookup(cfg)
    assert d._model_host() == "brain"
    assert DirectoryLookup({"paiste": {"models": {"claude": {"via": "claude"}}}})._model_host() == ""
    argv = DirectoryLookup({"paiste": {"lookup_org": "vrm-prod", "lookup_ssh": "brain"}})._argv(
        ["data", "query", "--query", "SELECT Id FROM Contact", "--json"])
    assert argv[0] == "ssh" and "brain" in argv and "sf data query" in argv[-1] and "-o vrm-prod" in argv[-1]


def test_configured_org_uses_ssh_host_when_local_sf_is_broken(monkeypatch):
    """lookup_org set, local sf is a wrapper that cannot run: route through the ssh model host."""
    cfg = {"paiste": {"lookup_org": "vrm-prod", "models": {"brain": {"via": "ssh", "ssh_host": "brain"}}}}
    d = DirectoryLookup(cfg)
    monkeypatch.setattr(d, "_local_sf_runs", lambda: False)
    calls = []

    def fake_exec(rest, deadline):
        calls.append((list(rest), d.ssh))
        return {"result": {}}

    monkeypatch.setattr(d, "_exec", fake_exec)
    d._pick_org(time.monotonic() + 5)
    assert d.org == "vrm-prod" and d.ssh == "brain"
    assert calls and all(h == "brain" for _, h in calls)
