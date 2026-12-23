"""Minimal OpenRouter chat client with a per-run call log.

Only transient failures (HTTP 408/429/5xx, network errors, timeouts) are
retried here, at most ``max_retries`` times. An error that is worth sending
again (transient, or no usable content) is raised with ``retryable=True`` so a
caller with its own retry policy, like the simulator, can resend. Every
attempt, failed or not, is appended to the call log so a run can be audited
afterwards. The API key is read from the environment and never written anywhere.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API_URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_RETRIES = 2
TIMEOUT_S = 180
TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
# The settings RoleClient reads from a role's config; load_config rejects any other key.
ROLE_KEYS = ("model", "temperature", "json", "max_tokens", "provider")


class OpenRouterError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def api_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise OpenRouterError("OPENROUTER_API_KEY is not set (see .env.example)")
    return key


class RoleClient:
    """Calls one configured model for one experimental role (simulator/npc/judge)."""

    def __init__(self, role: str, cfg: dict[str, Any], log_path: Path, max_retries: int = MAX_RETRIES,
                 allow_empty_content: bool = False) -> None:
        """allow_empty_content: an empty or blank reply is returned as the model's answer (the NPC)."""
        if not isinstance(cfg.get("model"), str) or not cfg["model"]:
            raise OpenRouterError(f"config.models.{role}.model must be a nonempty string")
        self.role = role
        self.cfg = cfg
        self.log_path = log_path
        self.max_retries = max_retries
        self.allow_empty_content = allow_empty_content
        self._key = api_key()

    def __call__(self, messages: list[dict[str, str]]) -> str:
        body: dict[str, Any] = {
            "model": self.cfg["model"],
            "messages": messages,
            "temperature": self.cfg.get("temperature", 0.7),
            "usage": {"include": True},
        }
        if self.cfg.get("json"):
            body["response_format"] = {"type": "json_object"}
        if self.cfg.get("max_tokens"):
            body["max_tokens"] = self.cfg["max_tokens"]
        if self.cfg.get("provider"):
            body["provider"] = self.cfg["provider"]
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        for attempt in range(self.max_retries + 1):
            started = time.time()
            record: dict[str, Any] = {
                "role": self.role, "requested_model": self.cfg["model"],
                "attempt": attempt, "request_messages": messages,
            }
            try:
                req = urllib.request.Request(API_URL, data=data, headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "X-Title": "sage-attachment-sim",
                })
                with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:500]
                record.update(status="http_error", http_status=exc.code, error=detail,
                              latency_s=round(time.time() - started, 2))
                self._log(record)
                if exc.code in TRANSIENT_HTTP and attempt < self.max_retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise OpenRouterError(f"{self.role}: HTTP {exc.code}: {detail}",
                                      retryable=exc.code in TRANSIENT_HTTP) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                record.update(status="network_error", error=repr(exc),
                              latency_s=round(time.time() - started, 2))
                self._log(record)
                if attempt < self.max_retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise OpenRouterError(f"{self.role}: network error: {exc!r}", retryable=True) from exc
            record["latency_s"] = round(time.time() - started, 2)
            if "error" in payload:
                record.update(status="api_error", error=payload["error"])
                self._log(record)
                code = payload["error"].get("code") if isinstance(payload["error"], dict) else None
                raise OpenRouterError(f"{self.role}: API error: {payload['error']}", retryable=code in TRANSIENT_HTTP)
            try:
                content = payload["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                record.update(status="malformed_response", error=str(payload)[:500])
                self._log(record)
                raise OpenRouterError(f"{self.role}: response has no message content", retryable=True) from exc
            if not isinstance(content, str):
                record.update(status="malformed_response", error=str(payload)[:500])
                self._log(record)
                raise OpenRouterError(f"{self.role}: message content is {content!r}, not text", retryable=True)
            if not content.strip() and not self.allow_empty_content:
                record.update(status="empty_content", finish_reason=payload["choices"][0].get("finish_reason"))
                self._log(record)
                raise OpenRouterError(f"{self.role}: empty content from {payload.get('model')}", retryable=True)
            record.update(
                status="ok", returned_model=payload.get("model"), provider=payload.get("provider"),
                generation_id=payload.get("id"), usage=payload.get("usage"),
                finish_reason=payload["choices"][0].get("finish_reason"), content=content,
            )
            self._log(record)
            return content
        raise AssertionError("unreachable")

    def _log(self, record: dict[str, Any]) -> None:
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
