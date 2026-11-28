"""LLM providers for patchpilot.

All providers are free-tier routes. The default (Pollinations anonymous tier)
needs no API key and no signup. Others are pluggable via environment variables.

Every call records the model name, token usage (when reported) and latency so
benchmark reports can state exactly what was used.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


@dataclass
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0


@dataclass
class CallLog:
    entries: list = field(default_factory=list)

    def add(self, purpose: str, resp: LLMResponse):
        self.entries.append({
            "purpose": purpose,
            "model": resp.model,
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "latency_s": round(resp.latency_s, 2),
        })

    def totals(self):
        return {
            "calls": len(self.entries),
            "prompt_tokens": sum(e["prompt_tokens"] for e in self.entries),
            "completion_tokens": sum(e["completion_tokens"] for e in self.entries),
            "latency_s": round(sum(e["latency_s"] for e in self.entries), 2),
        }


class LLMError(Exception):
    pass


class BaseProvider:
    name = "base"

    def __init__(self, max_retries: int = 3, timeout: int = 180):
        self.max_retries = max_retries
        self.timeout = timeout

    def complete(self, system: str, user: str, purpose: str = "general") -> LLMResponse:
        raise NotImplementedError

    def _post_json(self, url: str, payload: dict, headers: dict) -> dict:
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", **headers}
        last_err = None
        for attempt in range(self.max_retries):
            self._throttle()
            req = urllib.request.Request(url, data=body, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    result = json.load(r)
                # Throttle is measured from the RESPONSE time: the server's
                # rate window starts when it answers, so aligning to it
                # avoids a wasted 402 round-trip.
                self._last_call = time.time()
                return result
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode(errors="replace")[:400]
                except Exception:
                    pass
                last_err = LLMError(f"HTTP {e.code} from {url}: {detail}")
                # 402 here is the provider's FREE_LIMIT rate signal, and 429
                # is the usual one. Honor the server's own retry hint.
                if e.code in (402, 429):
                    wait = self._retry_after(detail, e.headers)
                    if wait is not None:
                        time.sleep(min(wait + 3, 120))
                        continue
                if e.code not in (408, 409, 425, 429, 500, 502, 503, 504):
                    raise last_err
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last_err = LLMError(f"request to {url} failed: {e}")
            time.sleep(min(2 ** attempt * 3, 30))
        raise last_err

    # Providers may set a minimum seconds-between-calls to respect a
    # published rate limit (e.g. Pollinations anonymous: 1 reply / 45s / IP).
    min_interval_s: float = 0.0
    _last_call: float = 0.0

    def _throttle(self):
        if self.min_interval_s > 0 and self._last_call:
            gap = time.time() - self._last_call
            if gap < self.min_interval_s:
                time.sleep(self.min_interval_s - gap)
        self._last_call = time.time()

    @staticmethod
    def _retry_after(detail: str, headers) -> float:
        import re
        if headers and headers.get("Retry-After"):
            try:
                return float(headers["Retry-After"])
            except ValueError:
                pass
        m = re.search(r"[Rr]etry after (\d+)s", detail or "")
        if m:
            return float(m.group(1))
        return 45.0


class PollinationsProvider(BaseProvider):
    """Pollinations anonymous text tier. Free, no key, no signup.

    Verified working 2026-11-28. Anonymous tier exposes one chat model.
    Rate limits for anonymous use are not published; keep volume low.
    """

    name = "pollinations"
    DEFAULT_URL = "https://text.pollinations.ai/openai"

    def __init__(self, model: str = "openai-fast", **kw):
        kw.setdefault("max_retries", 6)
        super().__init__(**kw)
        self.model = model
        self.url = os.environ.get("PATCHPILOT_POLLINATIONS_URL", self.DEFAULT_URL)
        # Verified 2026-11-28 from the API's own 402 FREE_LIMIT response:
        # anonymous tier = 1 reply every 45 seconds per IP.
        self.min_interval_s = 48.0

    def complete(self, system: str, user: str, purpose: str = "general") -> LLMResponse:
        t0 = time.time()
        d = self._post_json(self.url, {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }, headers={})
        choice = d["choices"][0]["message"]
        usage = d.get("usage") or {}
        return LLMResponse(
            content=choice.get("content") or "",
            model=d.get("model", self.model),
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            latency_s=time.time() - t0,
        )


class GitHubModelsProvider(BaseProvider):
    """GitHub Models free tier (https://github.com/marketplace/models).

    Needs a GitHub personal access token in GITHUB_TOKEN. Free quotas apply
    per model. NOTE: untested from the build sandbox (egress stubbed the
    endpoint); expected to work from a normal network.
    """

    name = "github-models"
    DEFAULT_URL = "https://models.github.ai/inference/chat/completions"

    def __init__(self, model: str = "openai/gpt-4o-mini", **kw):
        super().__init__(**kw)
        self.model = model
        self.token = os.environ.get("GITHUB_TOKEN", "")
        if not self.token:
            raise LLMError("GITHUB_TOKEN is not set")
        self.url = os.environ.get("PATCHPILOT_GH_MODELS_URL", self.DEFAULT_URL)

    def complete(self, system: str, user: str, purpose: str = "general") -> LLMResponse:
        t0 = time.time()
        d = self._post_json(self.url, {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }, headers={"Authorization": f"Bearer {self.token}"})
        choice = d["choices"][0]["message"]
        usage = d.get("usage") or {}
        return LLMResponse(
            content=choice.get("content") or "",
            model=d.get("model", self.model),
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            latency_s=time.time() - t0,
        )


class GeminiProvider(BaseProvider):
    """Google AI Studio free tier. Needs GEMINI_API_KEY. Untested in sandbox."""

    name = "gemini"

    def __init__(self, model: str = "gemini-2.0-flash", **kw):
        super().__init__(**kw)
        self.model = model
        self.key = os.environ.get("GEMINI_API_KEY", "")
        if not self.key:
            raise LLMError("GEMINI_API_KEY is not set")

    def complete(self, system: str, user: str, purpose: str = "general") -> LLMResponse:
        t0 = time.time()
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{self.model}:generateContent?key={self.key}")
        d = self._post_json(url, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
        }, headers={})
        cand = d["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in cand)
        usage = d.get("usageMetadata") or {}
        return LLMResponse(
            content=text,
            model=self.model,
            prompt_tokens=usage.get("promptTokenCount", 0),
            completion_tokens=usage.get("candidatesTokenCount", 0),
            latency_s=time.time() - t0,
        )


PROVIDERS = {
    "pollinations": PollinationsProvider,
    "github-models": GitHubModelsProvider,
    "gemini": GeminiProvider,
}


def get_provider(name: str = "pollinations", **kw) -> BaseProvider:
    if name not in PROVIDERS:
        raise LLMError(f"unknown provider {name!r}; choices: {sorted(PROVIDERS)}")
    return PROVIDERS[name](**kw)
