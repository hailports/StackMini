"""Monthly paid-AI limits. The ledger stores costs, never keys."""

from __future__ import annotations

import json
import math
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from hailports.activity import record
from hailports.httpjson import ProviderError
from hailports.paths import data_dir
from hailports.stats import estimate_tokens

_THREAD_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_DEFAULT_MAX_TOKENS = 512


def _reached(spent: float, threshold: float) -> bool:
    return spent + 1e-12 >= threshold


def month_key(now: datetime | None = None) -> str:
    stamp = now or datetime.now(timezone.utc)
    return stamp.strftime("%Y-%m")


def _spend(cfg: dict) -> dict:
    block = cfg.get("spend") or {}
    return block if isinstance(block, dict) else {}


def finite_amount(raw, label: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ProviderError(
            f"{label} is not a usable dollar amount.",
            "Use a finite number that is zero or more.",
        ) from exc
    if not math.isfinite(value) or value < 0:
        raise ProviderError(
            f"{label} is not a usable dollar amount.",
            "NaN, infinity, and negative amounts are rejected. Paid calls stay off until this is repaired.",
        )
    return value


def overall_limit(cfg: dict) -> float | None:
    raw = _spend(cfg).get("monthly_usd")
    if raw is None or raw == "":
        return None
    return finite_amount(raw, "The monthly spending limit")


def provider_limit(cfg: dict, provider_id: str) -> float | None:
    limits = _spend(cfg).get("providers") or {}
    if not isinstance(limits, dict) or provider_id not in limits:
        return None
    return finite_amount(limits[provider_id], f"The monthly limit for {provider_id}")


def price_for(cfg: dict, provider_id: str) -> dict:
    prices = _spend(cfg).get("prices") or {}
    row = prices.get(provider_id) if isinstance(prices, dict) else None
    if not isinstance(row, dict):
        return {}
    checked = {}
    for key in ("input_per_million", "output_per_million"):
        if key in row:
            checked[key] = finite_amount(row[key], f"The {key} price for {provider_id}")
    return checked


def _token_cost(price: dict, prompt: int, completion: int) -> float | None:
    if "input_per_million" not in price or "output_per_million" not in price:
        return None
    return (prompt * float(price["input_per_million"]) + completion * float(price["output_per_million"])) / 1_000_000


def _whole(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _reported_cost(blob) -> float | None:
    if not isinstance(blob, dict) or "cost" not in blob:
        return None
    cost = blob.get("cost")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    return float(cost)


def _usage_counts(reply) -> tuple[int, int] | None:
    raw = getattr(reply, "raw", None) or {}
    if not isinstance(raw, dict):
        return None
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else None
    meta = raw.get("usageMetadata") if isinstance(raw.get("usageMetadata"), dict) else None
    if usage:
        prompt = _whole(usage.get("prompt_tokens", usage.get("input_tokens")))
        completion = _whole(usage.get("completion_tokens", usage.get("output_tokens")))
        if prompt is None or completion is None:
            return None
        details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
        output_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
        reasoning = _whole(details.get("reasoning_tokens")) or 0
        thinking = _whole(output_details.get("thinking_tokens")) or 0
        # OpenAI completion_tokens already includes reasoning. Anthropic output_tokens already includes thinking.
        # If a provider reports reasoning beside a smaller visible count, total minus prompt catches it.
        output = completion
        total = usage.get("total_tokens")
        whole_total = _whole(total)
        if whole_total is not None and whole_total >= prompt:
            output = max(output, whole_total - prompt)
        if reasoning > completion:
            output = max(output, completion + reasoning)
        if thinking > completion:
            output = max(output, completion + thinking)
        return prompt, output
    if meta:
        prompt = _whole(meta.get("promptTokenCount"))
        candidates = _whole(meta.get("candidatesTokenCount"))
        if prompt is None or candidates is None:
            return None
        thoughts = _whole(meta.get("thoughtsTokenCount")) or 0
        tool_prompt = _whole(meta.get("toolUsePromptTokenCount")) or 0
        output = candidates + thoughts
        total = _whole(meta.get("totalTokenCount"))
        if total is not None and total >= prompt + tool_prompt:
            output = max(output, total - prompt - tool_prompt)
        return prompt, output
    return None


def cost_of(cfg: dict, provider_id: str, reply) -> float | None:
    raw = getattr(reply, "raw", None) or {}
    usage = raw.get("usage") if isinstance(raw, dict) else None
    for blob in (raw, usage):
        reported = _reported_cost(blob)
        if reported is not None:
            return finite_amount(reported, f"The reported cost for {provider_id}")
        if isinstance(blob, dict) and "cost" in blob:
            return None
    price = price_for(cfg, provider_id)
    counts = _usage_counts(reply)
    if counts is None:
        return None
    prompt, completion = counts
    text = str(getattr(reply, "text", "") or "")
    if text.strip() and completion == 0:
        return None
    if prompt == 0 and completion == 0:
        return None
    return _token_cost(price, prompt, completion)


def reserve_tokens(text: str) -> int:
    """Cautious upper bound for a reservation. Not used as the settled cost."""
    raw = text or ""
    return len(raw.encode("utf-8")) + 16


def _sent_text(messages) -> str:
    from hailports.providers.base import message_text
    parts = [message_text(messages or [])]
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        for key in ("tool_calls", "tools", "function_call"):
            if message.get(key):
                parts.append(json.dumps(message.get(key), ensure_ascii=False))
    return "\n".join(parts)


def max_chat_cost(cfg: dict, provider_id: str, messages, max_tokens: int, image_bytes: int = 0) -> float | None:
    price = price_for(cfg, provider_id)
    prompt = reserve_tokens(_sent_text(messages)) + 8 * max(1, len(messages or []))
    if image_bytes:
        prompt += max(1000, (int(image_bytes) + 99) // 100)
    elif any(_has_image(message) for message in (messages or []) if isinstance(message, dict)):
        prompt += 1000
    return _token_cost(price, prompt, max(0, int(max_tokens)))


def max_embed_cost(cfg: dict, provider_id: str, texts) -> float | None:
    price = price_for(cfg, provider_id)
    tokens = sum(reserve_tokens(str(text)) for text in (texts or []))
    return _token_cost(price, tokens, 0)


def _has_image(message: dict) -> bool:
    content = message.get("content")
    if not isinstance(content, list):
        return False
    return any(isinstance(block, dict) and block.get("type") == "image_url" for block in content)


def unmeasured_route(name: str) -> ProviderError:
    return ProviderError(
        f"{name} cannot be measured, so full auto will not use it.",
        "Use a priced provider that reports usage, or the local model.",
    )


def _thread_lock(path: Path) -> threading.RLock:
    key = str(path)
    with _THREAD_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


class _FileLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        if os.fstat(self.fd).st_size < 1:
            os.write(self.fd, b"0")
        if sys.platform == "win32":
            import msvcrt
            os.lseek(self.fd, 0, os.SEEK_SET)
            msvcrt.locking(self.fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.fd is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt
                os.lseek(self.fd, 0, os.SEEK_SET)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)
            self.fd = None


class SpendBook:
    def __init__(self, cfg: dict, path: Path | None = None) -> None:
        self.cfg = cfg
        self.path = path or (data_dir() / "spend.json")
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.marker = self.path.with_name(self.path.name + ".exists")

    def _locked(self):
        thread_lock = _thread_lock(self.lock_path)
        thread_lock.acquire()
        file_lock = _FileLock(self.lock_path)
        try:
            file_lock.__enter__()
        except Exception:
            thread_lock.release()
            raise
        return thread_lock, file_lock

    def _unlock(self, held) -> None:
        thread_lock, file_lock = held
        try:
            file_lock.__exit__(None, None, None)
        finally:
            thread_lock.release()

    def _empty(self) -> dict:
        return {"month": month_key(), "providers": {}, "reserved": {}, "unknown": [], "reasons": {}}

    def _damaged(self) -> ProviderError:
        return ProviderError(
            "The spending record is damaged, so paid calls stay stopped.",
            "Repair or replace spend.json, then retry. Paid calls do not resume from a damaged record.",
        )

    def _valid_month(self, value) -> bool:
        if not isinstance(value, str) or len(value) != 7 or value[4] != "-":
            return False
        year, month = value.split("-")
        return year.isdigit() and month.isdigit() and 1 <= int(month) <= 12

    def _load(self) -> dict:
        if not self.path.is_file():
            if self.marker.is_file():
                raise ProviderError(
                    "The spending record is missing, so paid calls stay stopped.",
                    "Confirm a reset only if the old record should be cleared. Paid calls do not resume from a missing record.",
                )
            return self._empty()
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise self._damaged() from exc
        if not isinstance(doc, dict):
            raise self._damaged()
        month = doc.get("month")
        if month != month_key():
            if not self._valid_month(month) or str(month) > month_key():
                raise self._damaged()
            return self._empty()
        providers = doc.get("providers") or {}
        reserved = doc.get("reserved") or {}
        unknown = doc.get("unknown") or []
        reasons = doc.get("reasons") or {}
        if not isinstance(providers, dict) or not isinstance(reserved, dict) or not isinstance(unknown, list) or not isinstance(reasons, dict):
            raise self._damaged()
        clean_providers = {}
        clean_reserved = {}
        try:
            for key, value in providers.items():
                clean_providers[str(key)] = finite_amount(value, "A recorded spend")
            for key, value in reserved.items():
                clean_reserved[str(key)] = finite_amount(value, "A reserved spend")
        except ProviderError as exc:
            raise self._damaged() from exc
        doc["providers"] = clean_providers
        doc["reserved"] = clean_reserved
        doc["unknown"] = [str(item) for item in unknown]
        doc["reasons"] = {str(key): str(value) for key, value in reasons.items()}
        return doc

    def _save(self, doc: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(doc, indent=2) + "\n"
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)
        self.marker.write_text("spend record exists\n", encoding="utf-8")

    def confirm_reset(self) -> None:
        held = self._locked()
        try:
            self._save(self._empty())
        finally:
            self._unlock(held)

    def _held(self, doc: dict, provider_id: str | None = None) -> float:
        if provider_id is None:
            settled = sum(doc["providers"].values())
            reserved = sum(doc["reserved"].values())
            return float(settled) + float(reserved)
        return float(doc["providers"].get(provider_id) or 0) + float(doc["reserved"].get(provider_id) or 0)

    def spent(self, provider_id: str | None = None) -> float:
        held = self._locked()
        try:
            return self._held(self._load(), provider_id)
        finally:
            self._unlock(held)

    def _check(self, doc: dict, provider_id: str, max_cost: float | None) -> str:
        limit = overall_limit(self.cfg)
        if limit is None:
            raise ProviderError(
                "No monthly spending limit is set, so paid calls stay off.",
                "Set spend.monthly_usd in the config, then retry. Local answers still work.",
            )
        own = provider_limit(self.cfg, provider_id)
        price_for(self.cfg, provider_id)
        total = self._held(doc)
        own_spent = self._held(doc, provider_id)
        if _reached(total, limit):
            raise ProviderError(
                "This month's paid limit is used up.",
                "Wait until next month, raise the limit, or use the local model.",
            )
        if own is not None and _reached(own_spent, own):
            raise ProviderError(
                f"{provider_id}'s monthly limit is used up.",
                "Use another connected provider, the local model, or wait until next month.",
            )
        if provider_id in doc.get("unknown", []):
            reason = doc.get("reasons", {}).get(provider_id) or "the cost is unknown"
            raise ProviderError(
                f"{provider_id} is stopped because {reason}.",
                "Add a usable price for this provider, or use another provider or the local model.",
            )
        if max_cost is None:
            raise ProviderError(
                f"{provider_id} is stopped because the cost is unknown.",
                "Add spend.prices for this provider, with finite input and output prices.",
            )
        if total + max_cost > limit + 1e-12:
            raise ProviderError(
                "This month's paid limit is used up.",
                "Wait until next month, raise the limit, or use the local model.",
            )
        if own is not None and own_spent + max_cost > own + 1e-12:
            raise ProviderError(
                f"{provider_id}'s monthly limit is used up.",
                "Use another connected provider, the local model, or wait until next month.",
            )
        if _reached(total, limit * 0.8):
            return "Paid spend is at least 80% of this month's limit."
        if own is not None and _reached(own_spent, own * 0.8):
            return "This provider is at least 80% of its monthly limit."
        return ""

    def before(self, provider_id: str, max_cost: float | None = None) -> str:
        held = self._locked()
        try:
            doc = self._load()
            if max_cost is None:
                max_cost = max_chat_cost(self.cfg, provider_id, [{"role": "user", "content": "x"}], _DEFAULT_MAX_TOKENS)
            elif not math.isfinite(max_cost) or max_cost < 0:
                raise ProviderError(
                    f"{provider_id} is stopped because the cost is unknown.",
                    "The reserved cost must be a finite dollar amount.",
                )
            return self._check(doc, provider_id, max_cost)
        finally:
            self._unlock(held)

    def reserve(self, provider_id: str, max_cost: float | None) -> str:
        held = self._locked()
        try:
            doc = self._load()
            warning = self._check(doc, provider_id, max_cost)
            doc["reserved"][provider_id] = float(doc["reserved"].get(provider_id) or 0) + float(max_cost)
            self._save(doc)
            return warning
        finally:
            self._unlock(held)

    def settle(self, provider_id: str, reserved: float, reply) -> None:
        held = self._locked()
        try:
            doc = self._load()
            current = float(doc["reserved"].get(provider_id) or 0)
            doc["reserved"][provider_id] = max(0.0, current - float(reserved))
            cost = cost_of(self.cfg, provider_id, reply)
            if cost is None:
                # The call may already have been charged. Keep the reservation and stop this provider.
                doc["reserved"][provider_id] = float(doc["reserved"].get(provider_id) or 0) + float(reserved)
                if provider_id not in doc["unknown"]:
                    doc["unknown"].append(provider_id)
                doc["reasons"][provider_id] = "the provider did not report a cost that can be counted"
            else:
                doc["providers"][provider_id] = float(doc["providers"].get(provider_id) or 0) + float(cost)
                if float(cost) > float(reserved) + 1e-12:
                    doc["reasons"][provider_id] = "the real cost was above the reservation and was recorded in full"
            self._save(doc)
        finally:
            self._unlock(held)

    def release(self, provider_id: str, reserved: float) -> None:
        held = self._locked()
        try:
            doc = self._load()
            current = float(doc["reserved"].get(provider_id) or 0)
            doc["reserved"][provider_id] = max(0.0, current - float(reserved))
            self._save(doc)
        finally:
            self._unlock(held)

    def keep_reservation(self, provider_id: str, reason: str) -> None:
        held = self._locked()
        try:
            doc = self._load()
            doc["reasons"][provider_id] = reason
            self._save(doc)
        finally:
            self._unlock(held)

    def after(self, provider_id: str, reply) -> None:
        """Record a finished call. Used by checks that already know the cost."""
        held = self._locked()
        try:
            doc = self._load()
            cost = cost_of(self.cfg, provider_id, reply)
            if cost is None:
                if provider_id not in doc["unknown"]:
                    doc["unknown"].append(provider_id)
                doc["reasons"][provider_id] = "the provider did not report a cost that can be counted"
            else:
                doc["providers"][provider_id] = float(doc["providers"].get(provider_id) or 0) + float(cost)
            self._save(doc)
        finally:
            self._unlock(held)


class SpendGate:
    """Reserve the highest possible cost before a paid call, then settle the real cost."""

    def __init__(self, inner, book: SpendBook, provider_id: str) -> None:
        self.inner = inner
        self.book = book
        self.provider_id = provider_id
        self.label = getattr(inner, "label", provider_id)
        self.provider = getattr(inner, "provider", provider_id)
        self.model = getattr(inner, "model", "")

    def _warning_now(self) -> str:
        limit = overall_limit(self.book.cfg)
        if limit is not None and _reached(self.book.spent(), limit * 0.8):
            return "Paid spend is at least 80% of this month's limit."
        own = provider_limit(self.book.cfg, self.provider_id)
        if own is not None and _reached(self.book.spent(self.provider_id), own * 0.8):
            return "This provider is at least 80% of its monthly limit."
        return ""

    def _missing_key(self) -> bool:
        if not hasattr(self.inner, "api_key") or getattr(self.inner, "label", "") == "local":
            return False
        return not str(getattr(self.inner, "api_key", "") or "").strip()

    def _run(self, max_cost, call):
        if self._missing_key():
            raise ProviderError(
                "No API key is set, so the paid call was not sent.",
                "Add the key, then retry.",
                unsent=True,
            )
        try:
            warning = self.book.reserve(self.provider_id, max_cost)
        except ProviderError as exc:
            record("paid-call", self.provider_id, "blocked: " + exc.what)
            raise
        try:
            reply = call()
        except Exception as exc:
            if getattr(exc, "unsent", False):
                self.book.release(self.provider_id, float(max_cost or 0))
                record("paid-call", self.provider_id, "reservation released because nothing was sent")
            else:
                self.book.keep_reservation(self.provider_id, "the call failed or timed out after it was sent")
                record("paid-call", self.provider_id, "reservation kept after a failed call")
            raise
        self.book.settle(self.provider_id, float(max_cost or 0), reply)
        warning = warning or self._warning_now()
        over = ""
        try:
            reasons = json.loads(self.book.path.read_text(encoding="utf-8")).get("reasons") or {}
            over = str(reasons.get(self.provider_id) or "")
        except (OSError, json.JSONDecodeError, AttributeError):
            over = ""
        if "above the reservation" in over:
            warning = (warning + " " if warning else "") + "The real cost was above the reservation and was recorded in full."
        record("paid-call", self.provider_id, "warning" if warning else "ok")
        if warning and hasattr(reply, "raw"):
            reply.raw = dict(reply.raw or {})
            reply.raw["spend_warning"] = warning
        return reply

    def chat(self, messages, max_tokens: int = 512, temperature: float = 0.2):
        max_cost = max_chat_cost(self.book.cfg, self.provider_id, messages, max_tokens)
        return self._run(max_cost, lambda: self.inner.chat(messages, max_tokens=max_tokens, temperature=temperature))

    def vision(self, prompt, png, max_tokens: int = 512):
        messages = [{"role": "user", "content": prompt}]
        max_cost = max_chat_cost(self.book.cfg, self.provider_id, messages, max_tokens, image_bytes=len(png or b""))
        return self._run(max_cost, lambda: self.inner.vision(prompt, png, max_tokens=max_tokens))

    def embed(self, texts):
        max_cost = max_embed_cost(self.book.cfg, self.provider_id, texts)
        tokens = sum(estimate_tokens(str(text)) for text in (texts or []))
        if self._missing_key():
            raise ProviderError(
                "No API key is set, so the paid call was not sent.",
                "Add the key, then retry.",
                unsent=True,
            )
        try:
            warning = self.book.reserve(self.provider_id, max_cost)
        except ProviderError as exc:
            record("paid-call", self.provider_id, "blocked: " + exc.what)
            raise
        try:
            vectors = self.inner.embed(texts)
        except Exception as exc:
            if getattr(exc, "unsent", False):
                self.book.release(self.provider_id, float(max_cost or 0))
                record("paid-call", self.provider_id, "reservation released because nothing was sent")
            else:
                self.book.keep_reservation(self.provider_id, "the call failed or timed out after it was sent")
                record("paid-call", self.provider_id, "reservation kept after a failed call")
            raise
        if vectors is None:
            self.book.keep_reservation(self.provider_id, "the call failed or timed out after it was sent")
            record("paid-call", self.provider_id, "reservation kept after a failed call")
            return None
        reply = type("EmbedCost", (), {"prompt_tokens": tokens, "completion_tokens": 0, "text": "", "raw": {"usage": {"prompt_tokens": tokens, "completion_tokens": 0}}})()
        self.book.settle(self.provider_id, float(max_cost or 0), reply)
        warning = warning or self._warning_now()
        record("paid-call", self.provider_id, "warning" if warning else "ok")
        return vectors

    def health(self):
        return self.inner.health()

    def list_models(self):
        listing = getattr(self.inner, "list_models", None)
        if listing is None:
            return []
        return listing()


def gate_from_config(inner, cfg: dict, provider_id: str):
    if inner is None:
        return None
    if isinstance(inner, SpendGate):
        return inner
    return SpendGate(inner, SpendBook(cfg), provider_id)
