"""Several paid providers, tried in order. A missing key skips that provider."""

from __future__ import annotations

from hailports.httpjson import ProviderError


class CloudPool:
    def __init__(self, providers: list) -> None:
        self.providers = list(providers)
        first = self.providers[0] if self.providers else None
        self.label = getattr(first, "label", "cloud")
        self.provider = getattr(first, "provider", "cloud")
        self.model = getattr(first, "model", "")

    def _order(self):
        if not self.providers:
            raise ProviderError("No cloud provider is configured.", "Add a provider and its key, then retry.")
        return self.providers

    def chat(self, messages, max_tokens: int = 512, temperature: float = 0.2):
        last = None
        for provider in self._order():
            try:
                return provider.chat(messages, max_tokens=max_tokens, temperature=temperature)
            except ProviderError as exc:
                last = exc
        raise last

    def vision(self, prompt, png, max_tokens: int = 512):
        last = None
        for provider in self._order():
            try:
                return provider.vision(prompt, png, max_tokens=max_tokens)
            except ProviderError as exc:
                last = exc
        raise last

    def embed(self, texts):
        for provider in self._order():
            try:
                vectors = provider.embed(texts)
            except ProviderError:
                continue
            if vectors:
                self.label = getattr(provider, "label", self.label)
                return vectors
        return None

    def health(self):
        details = []
        for provider in self._order():
            ok, detail = provider.health()
            details.append(getattr(provider, "label", "cloud") + ": " + detail)
            if ok:
                return True, "; ".join(details)
        return False, "; ".join(details) or "no provider answered"

    def list_models(self) -> dict:
        found = {}
        for provider in self.providers:
            listing = getattr(provider, "list_models", None)
            found[getattr(provider, "label", "cloud")] = listing() if listing else []
        return found
