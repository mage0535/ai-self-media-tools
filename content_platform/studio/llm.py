"""Resilient multi-model LLM client (OpenAI chat/completions + OpenAI Responses SSE/JSON) with circuit breaker."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import StudioConfig

_BREAKER_LOCK = threading.Lock()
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
    if stripped.startswith("data:") or "\ndata:" in stripped or stripped.startswith("event:"):
        deltas: list[str] = []
        completed_text = ""
        in_tok = 0
        out_tok = 0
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
                if not deltas:
                    for item in resp.get("output") or []:
                        for part in (item.get("content") or []) if isinstance(item, dict) else []:
                            if isinstance(part, dict) and part.get("type") == "output_text":
                                completed_text += str(part.get("text") or "")
        return ("".join(deltas) or completed_text).strip(), in_tok, out_tok

    obj = json.loads(stripped)
    text = str(obj.get("output_text") or "").strip()
    if not text:
        chunks: list[str] = []
        for item in obj.get("output") or []:
            if not isinstance(item, dict):
                continue
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                    chunks.append(str(part.get("text") or ""))
        text = "".join(chunks).strip()
    usage = obj.get("usage") or {}
    return text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").casefold()
    return host in {"127.0.0.1", "localhost", "::1"}


class StudioLLMClient:
    """Ordered fallback client supporting /chat/completions and /v1/responses endpoints."""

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
            routes.append(
                {
                    "provider": "primary",
                    "base_url": url,
                    "api_key": config.llm_api_key,
                    "model": config.llm_model,
                    "timeout": 75,
                    "json_mode": True,
                }
            )
        if config.llm_fallbacks_json:
            try:
                parsed = json.loads(config.llm_fallbacks_json)
            except ValueError:
                parsed = []
            if isinstance(parsed, list):
                for row in parsed:
                    if not isinstance(row, dict) or not row.get("base_url") or not row.get("model"):
                        continue
                    key = str(row.get("api_key") or "").strip()
                    if not key and row.get("api_key_env"):
                        key = os.environ.get(str(row["api_key_env"]), "").strip()
                    if not key and config.llm_api_key and str(row.get("api_key_env", "")) == "":
                        key = config.llm_api_key
                    if not key:
                        continue
                    routes.append(
                        {
                            "provider": str(row.get("provider") or "openai-compatible"),
                            "base_url": str(row["base_url"]).strip(),
                            "api_key": key,
                            "model": str(row["model"]).strip(),
                            "timeout": int(row.get("timeout") or 90),
                            "disable_thinking": bool(row.get("disable_thinking", False)),
                            "json_mode": bool(row.get("json_mode", False)),
                        }
                    )
        return routes

    @property
    def available(self) -> bool:
        return len(self.routes) > 0

    def _call_single(
        self,
        route: dict[str, Any],
        *,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool = False,
        temperature: float = 0.4,
    ) -> LLMResponse:
        url = route["base_url"]
        prov = str(route.get("provider") or "openai-compatible").casefold()
        timeout = float(route.get("timeout") or 90)
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {route['api_key']}",
            "User-Agent": "ai-self-media-studio/2.3",
        }

        if prov == "openai-responses" or url.rstrip("/").endswith("/responses"):
            input_prompt = user_prompt
            if expect_json and "json" not in input_prompt:
                input_prompt = f"{user_prompt.rstrip()}\n\nReturn a valid json object."
            payload: dict[str, Any] = {
                "model": route["model"],
                "instructions": system_prompt,
                "input": [{"role": "user", "content": input_prompt}],
                "stream": True,
            }
            if expect_json:
                payload["text"] = {"format": {"type": "json_object"}}
        else:
            if not url.endswith("/chat/completions"):
                url = f"{url.rstrip('/')}/chat/completions"
            payload = {
                "model": route["model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
            }
            if expect_json and route.get("json_mode", True):
                payload["response_format"] = {"type": "json_object"}
            if route.get("disable_thinking"):
                payload["thinking"] = {"type": "disabled"}

        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            if _is_loopback_url(url)
            else urllib.request.build_opener()
        )
        started = time.perf_counter()
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        latency_ms = int((time.perf_counter() - started) * 1000)

        if prov == "openai-responses" or url.rstrip("/").endswith("/responses"):
            text, in_tok, out_tok = _parse_responses_body(raw)
        else:
            data = json.loads(raw)
            choice = ((data.get("choices") or [{}])[0]).get("message") or {}
            text = str(choice.get("content") or "").strip()
            usage = data.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)

        if not text:
            raise ValueError(f"empty LLM text from {route['model']}")
        return LLMResponse(
            text=text,
            provider=prov,
            model=route["model"],
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
        )

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool = False,
        temperature: float = 0.4,
    ) -> LLMResponse | None:
        """Attempt configured routes in order, skipping open circuit breakers."""
        if not self.routes:
            return None
        now = time.monotonic()
        failed_models: list[str] = []
        for route in self.routes:
            key = f"{route['base_url']}::{route['model']}"
            with _BREAKER_LOCK:
                if _CIRCUIT_OPEN_UNTIL.get(key, 0.0) > now:
                    failed_models.append(f"{route['model']}(circuit_open)")
                    continue
            try:
                res = self._call_single(
                    route,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    expect_json=expect_json,
                    temperature=temperature,
                )
                if failed_models:
                    res.fallback_from = ",".join(failed_models)
                return res
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                failed_models.append(f"{route['model']}({type(exc).__name__})")
                with _BREAKER_LOCK:
                    _CIRCUIT_OPEN_UNTIL[key] = time.monotonic() + 60.0
        return None
