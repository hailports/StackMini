"""Read-only CRM lookups by email address and account number, with invented data.

A book club newsletter stopped reaching one address. The thread names the address and a store
number, so the draft must look both up (SELECT and GET only), report what was found, and not
offer to check what was already checked. Field names come from `lookup_fields` in the config.
"""

import json
import os
import stat
import sys
import time

from hailports.clip import compose, lookups, shape
from hailports.clip.lookups import (
    DirectoryLookup,
    directory_facts,
    drop_lookup_offers,
    find_account_numbers,
    find_emails,
)

ME = ["Morgan Hale", "Morgan"]

FIELDS = {
    "number": "Store_Number__c",
    "number_word": "store",
    "account_status": "Shop_Status__c",
    "contact_status": "Reader_Status__c",
    "opt_in": "Newsletter_Opt_In__c",
    "list_view": "Newsletter_Readers",
    "list_word": "newsletter",
}


def _cfg(**more):
    return {"paiste": dict({"lookups": "on", "lookup_org": "books-prod", "lookup_fields": FIELDS}, **more)}


THREAD = """
From: Wren Abara <wren@example.com>
Date: Tuesday, May 4, 2027 at 10:12 AM
To: Morgan Hale <morgan@example.com>
Subject: Re: store 00000417 and the newsletter

Morgan, can you see why? I only press send. The newsletter goes to whoever the list picks.

From: Ines Moreau <ines@example.net>
Sent: Tuesday, May 4, 2027 9:40 AM
To: Wren Abara <wren@example.com>
Subject: store 00000417 and the newsletter

Hello Wren,

Our shop mailbox (frontdesk@shop.example.net) has had no newsletter since the spring reading list. Did it fall off?

Ines
Lantern Street Books, store 00000417
"""

OLD_DRAFT = """hey Wren,

I can't say yet why frontdesk@shop.example.net stopped getting the newsletter. the list picks readers by filter.

want me to check that address against the newsletter filters and get back to you?

best,
Morgan"""

VIEW_DESCRIBE = {
    "whereCondition": {
        "conjunction": "and",
        "conditions": [
            {"field": "Reader_Status__c", "operator": "equals", "values": ["'Active'"]},
            {"field": "RecordTypeId", "operator": "equals", "values": ["'012000000000001'"]},
            {"field": "Newsletter_Opt_In__c", "operator": "equals", "values": ["'Yes'"]},
            {"conjunction": "or", "conditions": [
                {"field": "MailingCountryCode", "operator": "equals", "values": ["'US'"]},
                {"field": "MailingCountryCode", "operator": "equals", "values": ["'CA'"]},
            ]},
            {"field": "HasOptedOutOfEmail", "operator": "equals", "values": ["false"]},
        ],
    }
}

SHOP_CONTACTS = [
    {"Id": "003000000000001AAA", "Name": "Lantern Street Front Desk", "Email": "owner@shop.example.net",
     "Account": {"Name": "Lantern Street Books", "Store_Number__c": "00000417"}, "Reader_Status__c": "Active",
     "RecordTypeId": "012000000000002AAA", "RecordType": {"Name": "Shop Login"},
     "Newsletter_Opt_In__c": None, "MailingCountryCode": None, "HasOptedOutOfEmail": False, "IsDeleted": False},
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
        out([{"Id": "00B000000000001AAA", "Name": "Newsletter Readers"}])
    if "from account" in q:
        out([{"Id": "001000000000001AAA", "Name": "Lantern Street Books", "Store_Number__c": "00000417",
              "RecordType": {"Name": "Independent Shop"}, "Shop_Status__c": "Active"}])
    if "from contact" in q and "where email" in q:
        out([])
    if "from contact" in q:
        out(json.loads(os.environ["CONTACTS"]))
sys.exit(2)
'''


def _install(tmp_path, monkeypatch, fail=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    if os.name == "nt":
        script = bin_dir / "sf.py"
        script.write_text(FAKE, encoding="utf-8")
        (bin_dir / "sf.cmd").write_text(
            "@echo off\r\n\"" + sys.executable + "\" \"%~dp0sf.py\" %*\r\n",
            encoding="utf-8",
        )
    else:
        script = bin_dir / "sf"
        script.write_text(FAKE, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "sf.log"
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("SF_LOG", str(log))
    monkeypatch.setenv("VIEW", json.dumps(VIEW_DESCRIBE))
    monkeypatch.setenv("CONTACTS", json.dumps(SHOP_CONTACTS))
    monkeypatch.delenv("PAISTY_LOOKUP_ORG", raising=False)
    monkeypatch.delenv("PAISTY_LOOKUP_SSH", raising=False)
    if fail:
        monkeypatch.setenv("SF_FAIL", "1")
    else:
        monkeypatch.delenv("SF_FAIL", raising=False)
    return log


def test_thread_names_the_shop_mailbox_and_store_only():
    assert find_emails(THREAD) == ["frontdesk@shop.example.net"]
    assert find_account_numbers(THREAD, word="store") == ["00000417"]
    assert find_account_numbers("meeting on 2026-12-07 at 10") == []


def test_newsletter_thread_lookup_reports_no_contact_and_filters(tmp_path, monkeypatch):
    log = _install(tmp_path, monkeypatch)
    cfg = _cfg()
    facts = directory_facts(cfg, THREAD, tmp_path / "home")
    assert "CRM contact with email frontdesk@shop.example.net: none found, including deleted contacts." in facts
    assert "CRM account with store number 00000417: Lantern Street Books" in facts
    assert "Lantern Street Front Desk" in facts
    assert 'list view "Newsletter Readers"' in facts
    assert "Newsletter_Opt_In__c = Yes" in facts
    assert ("No CRM contact has email frontdesk@shop.example.net, "
            "so it is not on the Newsletter Readers list.") in facts
    assert "record type is Shop Login" in facts
    called = log.read_text(encoding="utf-8")
    assert "--all-rows" in called  # deleted contacts included
    assert "-o\tbooks-prod" in called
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
    assert directory_facts(_cfg(), THREAD, tmp_path / "home") == ""


def test_rest_describe_is_get_only():
    ok = DirectoryLookup._rest_ok
    base = ["api", "request", "rest", "/services/data/v62.0/sobjects/Contact/listviews/00B000000000001AAA/describe"]
    assert ok(base + ["-X", "GET"])
    assert not ok(base + ["-X", "PATCH"])
    assert not ok(base + ["-X", "DELETE"])
    assert not ok(["api", "request", "rest", "/services/data/v62.0/sobjects/Account/00B000000000001AAA", "-X", "GET"])


def test_old_offer_and_signoff_are_removed_when_lookup_answered():
    facts = "Facts I looked up (read-only):\nCRM contact with email x: none found"
    out = drop_lookup_offers(shape.finish(OLD_DRAFT, "email", ME), facts)
    assert "want me to check" not in out.lower()
    assert "best," not in out.lower()
    assert not out.rstrip().lower().endswith("morgan")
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
    cfg = _cfg(me=", ".join(ME))
    text, ctx, _ = compose.draft(doc, cfg, "rules", fake, code_roots=[])
    prompt = "\n".join(seen)
    assert "CRM LOOKUP" in prompt
    assert "none found, including deleted contacts" in prompt
    assert "want me to check" not in text.lower()
    assert "best," not in text.lower()


def test_no_local_org_falls_back_to_the_ssh_model_host(tmp_path, monkeypatch):
    """sf is here but has no orgs: use the ssh host already in route.yaml."""
    cfg = {"paiste": {"models": {"brain": {"via": "ssh", "ssh_host": "brain"}, "claude": {"via": "claude"}}}}
    d = DirectoryLookup(cfg)
    assert d._model_host() == "brain"
    assert DirectoryLookup({"paiste": {"models": {"claude": {"via": "claude"}}}})._model_host() == ""
    argv = DirectoryLookup({"paiste": {"lookup_org": "books-prod", "lookup_ssh": "brain"}})._argv(
        ["data", "query", "--query", "SELECT Id FROM Contact", "--json"])
    assert argv[0] == "ssh" and "brain" in argv and "sf data query" in argv[-1] and "-o books-prod" in argv[-1]


def test_configured_org_uses_ssh_host_when_local_sf_is_broken(monkeypatch):
    """lookup_org set, local sf is a wrapper that cannot run: route through the ssh model host."""
    cfg = {"paiste": {"lookup_org": "books-prod", "models": {"brain": {"via": "ssh", "ssh_host": "brain"}}}}
    d = DirectoryLookup(cfg)
    monkeypatch.setattr(d, "_local_sf_runs", lambda: False)
    calls = []

    def fake_exec(rest, deadline):
        calls.append((list(rest), d.ssh))
        return {"result": {}}

    monkeypatch.setattr(d, "_exec", fake_exec)
    d._pick_org(time.monotonic() + 5)
    assert d.org == "books-prod" and d.ssh == "brain"
    assert calls and all(h == "brain" for _, h in calls)


def test_without_field_names_only_standard_fields_are_read(tmp_path, monkeypatch):
    """A CRM we know nothing about must not get a query with a field it does not have."""
    log = _install(tmp_path, monkeypatch)
    cfg = {"paiste": {"lookups": "on", "lookup_org": "books-prod"}}
    facts = directory_facts(cfg, THREAD, tmp_path / "home")
    assert "CRM account with account number 00000417: Lantern Street Books" in facts
    assert "contact status" not in facts and "list view" not in facts
    called = log.read_text(encoding="utf-8")
    assert "AccountNumber = '00000417'" in called and "__c" not in called


def test_a_field_name_that_is_not_a_name_is_ignored():
    names = lookups.CrmFields({"paiste": {"lookup_fields": {"number": "Id FROM User", "opt_in": "x'; --"}}})
    assert names.number == "AccountNumber" and names.opt_in == ""
