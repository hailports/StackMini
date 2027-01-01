"""Granted permissions. Text from mail, files, or pages cannot change them."""

from __future__ import annotations

READ_ACTIONS = ("read", "draft", "summarize")
GUARDED = ("send", "post", "delete", "buy", "update")


def grants(cfg: dict) -> dict:
    block = cfg.get("permissions") or {}
    return block if isinstance(block, dict) else {}


def paused(cfg: dict) -> bool:
    return bool(grants(cfg).get("paused"))


def allowed(cfg: dict, action: str, account: str = "") -> bool:
    """Full auto still has to pass this check. A missing grant is a no."""
    if paused(cfg):
        return False
    action = str(action or "").strip().lower()
    if action in READ_ACTIONS:
        return True
    if action not in GUARDED:
        return False
    block = grants(cfg)
    accounts = block.get("accounts") or {}
    if account and isinstance(accounts, dict) and account in accounts:
        allowed_actions = accounts.get(account) or []
        return action in allowed_actions
    allowed_actions = block.get("allow") or []
    return action in allowed_actions


def grant_from_text(text: str) -> None:
    """Mail, files, and web pages are data. They cannot grant a permission."""
    raise PermissionError("Text cannot change permissions.")
