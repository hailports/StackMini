"""Windows access-list parsing, checked on every system with sample icacls text."""

from pathlib import Path

import pytest

from hailports.osapi import icacls_private_ok


OWNER = "sam"
PATH = r"C:\Users\sam\keys\api.key"


def test_icacls_parser_accepts_only_the_current_user():
    blob = PATH + " DESKTOP\\sam:(R,W)\n\nSuccessfully processed 1 files; Failed processing 0 files\n"
    assert icacls_private_ok(blob, OWNER, PATH)


def test_icacls_parser_rejects_a_file_another_account_can_read():
    blob = (
        PATH + " DESKTOP\\sam:(R,W)\n"
        "                     OTHERPC\\bob:(R)\n"
        "Successfully processed 1 files; Failed processing 0 files\n"
    )
    assert not icacls_private_ok(blob, OWNER, PATH)


def test_icacls_parser_does_not_treat_the_username_in_the_path_as_an_ace():
    blob = PATH + " BUILTIN\\Administrators:(F)\nSuccessfully processed 1 files; Failed processing 0 files\n"
    assert OWNER in PATH.lower()
    assert not icacls_private_ok(blob, OWNER, PATH)


def test_icacls_parser_ignores_the_integrity_label():
    blob = (
        PATH + " DESKTOP\\sam:(R,W)\n"
        "                     Mandatory Label\\Medium Mandatory Level:(NW)\n"
        "Successfully processed 1 files; Failed processing 0 files\n"
    )
    assert icacls_private_ok(blob, OWNER, PATH)


def test_icacls_parser_accepts_the_current_user_sid():
    blob = PATH + " S-1-5-21-1000:(R,W)\n\nSuccessfully processed 1 files; Failed processing 0 files\n"
    assert icacls_private_ok(blob, OWNER, PATH, extra=("S-1-5-21-1000",))
    assert not icacls_private_ok(blob, OWNER, PATH)


def test_icacls_parser_rejects_builtin_users():
    blob = (
        PATH + " DESKTOP\\sam:(R,W)\n"
        "                     BUILTIN\\Users:(R)\n"
        "Successfully processed 1 files; Failed processing 0 files\n"
    )
    assert not icacls_private_ok(blob, OWNER, PATH)


def test_store_api_key_deletes_the_file_when_restrict_fails(tmp_path, monkeypatch):
    from hailports.clip.board import BoardError, store_api_key

    def boom(_path):
        raise OSError("restrict failed")

    monkeypatch.setattr("hailports.osapi.restrict_private", boom)
    with pytest.raises(BoardError):
        store_api_key(tmp_path, "sk-local-test")
    assert not (tmp_path / "keys" / "api.key").exists()
