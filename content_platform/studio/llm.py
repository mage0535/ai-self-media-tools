"""Resilient multi-model LLM client (OpenAI chat/completions + Responses SSE) with circuit breaker."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time
import urllib.error
from dataclasses import dataclass
from typing import Any

from . import budget
from .config import StudioConfig
from .runtime import get_logger, http_fetch

_LOG = get_logger("studio.llm")
_BREAKER_LOCK = threading.Lock()
_AUTHOR_SLOTS = threading.BoundedSemaphore(2)
_CIRCUIT_OPEN_UNTIL: dict[str, float] = {}


def clear_llm_circuit_breakers() -> None:
    """Reset per-endpoint cooldown breakers (mainly for unit tests)."""
    with _BREAKER_LOCK:
        _CIRCUIT_OPEN_UNTIL.clear()


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    fallback_from: str = ""


def _parse_responses_body(raw_text: str) -> tuple[str, int, int]:
    stripped = raw_text.strip()
    if not stripped:
        return "", 0, 0
    if stripped.startswith(("data:", "event:")) or "\ndata:" in stripped:
        deltas: list[str] = []
        completed_text = ""
        in_tok = out_tok = 0
        for line in stripped.splitlines():
            if not line.startswith("data:"):
                continue
            payload_str = line[5:].strip()
            if not payload_str or payload_str == "[DONE]":
                continue
            try:
                evt = json.loads(payload_str)
            except ValueError:
                continue
            if not isinstance(evt, dict):
                continue
            etype = str(evt.get("type") or "")
            if etype == "error":
                err = evt.get("error") if isinstance(evt.get("error"), dict) else evt
                raise ValueError(f"responses_api_error: {err.get('message', err)}")
            if etype == "response.failed":
                err = (evt.get("response") or {}).get("error") or {}
                raise ValueError(f"responses_failed: {err.get('message', err)}")
            if etype == "response.output_text.delta":
                deltas.append(str(evt.get("delta") or ""))
            elif etype == "response.output_text.done" and not deltas:
                completed_text += str(evt.get("text") or "")
            elif etype in {"response.completed", "response.done"}:
                resp = evt.get("response") or {}
                usage = resp.get("usage") or {}
                in_tok = int(usage.get("input_tokens") or in_tok)
                out_tok = int(usage.get("output_tokens") or out_tok)
                if not deltas and not completed_text:
                    for item in resp.get("output") or []:
                        if isinstance(item, dict):
                            for part in item.get("content") or []:
                                if isinstance(part, dict) and part.get("type") == "output_text":
                                    completed_text += str(part.get("text") or "")
        return ("".join(deltas) or completed_text).strip(), in_tok, out_tok

    obj = json.loads(stripped)
    text = str(obj.get("output_text") or "").strip()
    if not text:
        chunks = [
            str(part.get("text") or "")
            for item in (obj.get("output") or [])
            if isinstance(item, dict)
            for part in (item.get("content") or [])
            if isinstance(part, dict) and part.get("type") in {"output_text", "text"}
        ]
        text = "".join(chunks).strip()
    usage = obj.get("usage") or {}
    return text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)


class StudioLLMClient:
    """Ordered fallback client supporting /chat/completions and /v1/responses endpoints."""

    config: StudioConfig | None = None

    def __init__(self, config: StudioConfig) -> None:
        self.config = config
        self.routes = self._build_routes(config)

    @staticmethod
    def _build_routes(config: StudioConfig) -> list[dict[str, Any]]:
        routes: list[dict[str, Any]] = []
        if not config.llm_enabled:
            return routes
        if config.llm_base_url and config.llm_api_key and config.llm_model:
            url = config.llm_base_url
            if not url.endswith(("/chat/completions", "/responses")):
                url = f"{url.rstrip('/')}/chat/completions"
            routes.append({"provider": "primary", "base_url": url, "api_key": config.llm_api_key, "model": config.llm_model, "timeout": 75, "json_mode": True})
        if config.llm_fallbacks_json:
            try:
                parsed = json.loads(config.llm_fallbacks_json)
            except ValueError:
                parsed = []
            if isinstance(parsed, list):
                for row in parsed:
                    if not isinstance(row, dict) or not row.get("base_url") or not row.get("model"):
                        continue
                    key = str(row.get("api_key") or "").strip() or (os.environ.get(str(row["api_key_env"]), "").strip() if row.get("api_key_env") else "") or (config.llm_api_key if not row.get("api_key_env") else "")
                    if not key:
                        continue
                    routes.append({
                        "provider": str(row.get("provider") or "openai-compatible"),
                        "base_url": str(row["base_url"]).strip(),
                        "api_key": key,
                        "model": str(row["model"]).strip(),
                        "timeout": int(row.get("timeout") or 90),
                        "disable_thinking": bool(row.get("disable_thinking", False)),
                        "json_mode": bool(row.get("json_mode", False)),
                    })
        return [r for r in routes if not r["model"].casefold().startswith(("sensenova", "sense_nova", "gpt-6.1-sol"))]

    @property
    def available(self) -> bool:
        return len(self.routes) > 0

    def _call_single(self, route: dict[str, Any], *, system_prompt: str, user_prompt: str, expect_json: bool = False, temperature: float = 0.4) -> LLMResponse:
        url = route["base_url"]
        prov = str(route.get("provider") or "openai-compatible").casefold()
        if prov == "openai-responses" or url.rstrip("/").endswith("/responses"):
            inp = f"{user_prompt.rstrip()}\n\nReturn a valid json object." if (expect_json and "json" not in user_prompt) else user_prompt
            payload: dict[str, Any] = {"model": route["model"], "instructions": system_prompt, "input": [{"role": "user", "content": inp}], "stream": True}
            if expect_json:
                payload["text"] = {"format": {"type": "json_object"}}
        else:
            if not url.endswith("/chat/completions"):
                url = f"{url.rstrip('/')}/chat/completions"
            payload = {"model": route["model"], "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}], "temperature": temperature}
            if expect_json and route.get("json_mode", True):
                payload["response_format"] = {"type": "json_object"}
            if route.get("disable_thinking"):
                payload["thinking"] = {"type": "disabled"}

        responses = prov == "openai-responses" or url.rstrip("/").endswith("/responses")
        started = time.perf_counter()
        with budget.outbound(self.config, f"{route.get('provider')}:{route['model']}",
                             text=json.dumps(payload, ensure_ascii=False)) as hold:
            if hold:  # The reserved worst case is only an upper bound if the reply is capped too.
                payload["max_output_tokens" if responses else "max_tokens"] = hold.max_output_tokens
            raw = http_fetch(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {route['api_key']}"},
                method="POST",
                timeout=float(route.get("timeout") or 90),
                allow_loopback=True, bound_stream=True,
            ).decode("utf-8", errors="replace")
            latency_ms = int((time.perf_counter() - started) * 1000)

            if responses:
                text, in_tok, out_tok = _parse_responses_body(raw)
            else:
                data = json.loads(raw)
                text = str((((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
                usage = data.get("usage") or {}
                in_tok, out_tok = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
            if hold:
                hold.settle(in_tok, out_tok)

        if not text:
            raise ValueError(f"empty LLM text from {route['model']}")
        return LLMResponse(text=text, provider=prov, model=route["model"], input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms)

    def complete(self, *, system_prompt: str, user_prompt: str, expect_json: bool = False, temperature: float = 0.4) -> LLMResponse | None:
        if not self.routes:
            return None
        kwargs = dict(system_prompt=system_prompt, user_prompt=user_prompt,
                      expect_json=expect_json, temperature=temperature)
        if not getattr(self, "_structured_writer", False):
            return self._complete(**kwargs)
        from . import control
        while not _AUTHOR_SLOTS.acquire(timeout=0.25):
            control.check()
        try:
            control.check()
            return self._complete(**kwargs)
        finally:
            _AUTHOR_SLOTS.release()

    def _author_request(self, route, **kwargs):
        # Only the first-choice structured author can retry a refused request.
        # Never replay an ambiguous timeout, partial stream or successful generation.
        try:
            return self._call_single(route, **kwargs)
        except urllib.error.HTTPError as exc:
            if (exc.code != 429 or route is not self.routes[0] or budget.enabled(self.config)
                    or not getattr(self, "_structured_writer", False)):
                raise
            delay = (exc.headers or {}).get("Retry-After", "4").strip()
            if delay not in {"0", "1", "2", "3", "4", "5"}:
                raise
            exc.close()
        from . import control
        for _ in range(4 * max(1, int(delay))):
            control.check()
            time.sleep(.25)
        control.check()
        return self._call_single(route, **kwargs)

    def _complete(self, *, system_prompt, user_prompt, expect_json, temperature):
        now = time.monotonic()
        failed: list[str] = []
        # A pilot never fails over to another paid model on its own.
        for route in self.routes[:1] if budget.enabled(self.config) else self.routes:
            key = f"{route['base_url']}::{route['model']}"
            with _BREAKER_LOCK:
                if _CIRCUIT_OPEN_UNTIL.get(key, 0.0) > now:
                    failed.append(f"{route['model']}(circuit_open)")
                    continue
            try:
                res = self._author_request(route, system_prompt=system_prompt, user_prompt=user_prompt, expect_json=expect_json, temperature=temperature)
                if failed:
                    res.fallback_from = ",".join(failed)
                return res
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ValueError, KeyError, OSError) as exc:
                _LOG.warning("LLM route %s failed (%s)", route["model"], type(exc).__name__)
                failed.append(f"{route['model']}({type(exc).__name__})")
                with _BREAKER_LOCK:
                    _CIRCUIT_OPEN_UNTIL[key] = time.monotonic() + 60.0
        return None


def demonstration_writer(client):
    """Prefer the configured visual reasoning model for the two structured authoring passes.

    No new credentials or endpoints. The independent text audit retains the regular routing order.
    """
    from copy import copy
    routes = getattr(client, "routes", None)
    if not isinstance(routes, list) or not any(r["model"] == "gpt-6.2-sol" for r in routes):
        return client
    author = copy(client)
    ranking = ("gpt-6.2-sol", "gpt-6.3-astra", "deepseek-v4-pro")
    author.routes = sorted(routes, key=lambda r: ranking.index(r["model"]) if r["model"] in ranking else len(ranking))
    author._structured_writer = True
    return author
