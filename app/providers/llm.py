"""Grouping models: a deterministic fake, and an OpenAI-compatible client."""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.config import Settings
from app.segmentation.fallback import fallback_groups
from app.segmentation.units import Limits, Unit


class LLMError(RuntimeError):
    pass


class FakeGroupingModel:
    """Deterministic stand-in for a real model, with switchable failure modes so
    every fallback path can be exercised without network or cost.

    good      valid grouping
    drop      leaves out the last unit
    reorder   swaps the first two units
    overlong  puts everything in one group
    error     raises like a transport failure
    garbage   returns something that is not a list
    """

    BEHAVIORS = {"good", "drop", "reorder", "overlong", "error", "garbage"}

    def __init__(self, behavior: str = "good"):
        if behavior not in self.BEHAVIORS:
            raise ValueError(f"unknown fake behavior {behavior!r}")
        self.behavior = behavior

    def propose_groups(self, units: list[Unit], limits: Limits) -> Any:
        if self.behavior == "error":
            raise LLMError("simulated upstream timeout")
        if self.behavior == "garbage":
            return {"segments": "not a list"}
        groups = [
            {"unit_ids": list(g.unit_ids), "reason": "semantic"}
            for g in fallback_groups(units, limits)
        ]
        if self.behavior == "drop":
            groups[-1]["unit_ids"] = groups[-1]["unit_ids"][:-1] or [units[0].id]
        elif self.behavior == "reorder" and len(units) > 1:
            ids = [u.id for u in units]
            ids[0], ids[1] = ids[1], ids[0]
            groups = [{"unit_ids": ids, "reason": "semantic"}]
        elif self.behavior == "overlong":
            groups = [{"unit_ids": [u.id for u in units], "reason": "semantic"}]
        return groups


SYSTEM_PROMPT = (
    "You split text into segments for text-to-speech. You receive numbered units. "
    "You may ONLY decide where segments begin and end. Never rewrite, drop, duplicate "
    "or reorder unit ids. Keep one event, idea or emotional beat together; break at "
    "topic, scene or time changes and at paragraph ends. "
    'Reply with JSON only: {"segments":[{"unit_ids":[1,2],"reason":"..."}]}.'
)

RETRY_DELAYS_SECONDS = (1.0, 3.0)
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class OpenAICompatibleGroupingModel:
    """Chat Completions client with JSON mode.

    Retries connection errors and 429/5xx with a short backoff. Does not retry read
    timeouts: each attempt can already take the full timeout, and the request may
    have been billed."""

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        if not settings.llm_api_key:
            raise LLMError("LLM_API_KEY is not set")
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.llm_timeout_seconds)

    def propose_groups(self, units: list[Unit], limits: Limits) -> Any:
        body = {
            "model": self.settings.llm_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "minimum_chars": limits.minimum,
                            "target_chars": limits.target,
                            "maximum_chars": limits.maximum,
                            "units": [
                                {"id": u.id, "chars": u.chars, "text": u.text} for u in units
                            ],
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
        }
        payload = _extract_json(self._post(body))
        return payload.get("segments")

    def _post(self, body: dict[str, Any]) -> str:
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}"}
        for delay in (*RETRY_DELAYS_SECONDS, None):
            try:
                response = self.client.post(url, json=body, headers=headers)
            except httpx.ReadTimeout as exc:
                raise LLMError("model request timed out") from exc
            except httpx.TransportError as exc:
                if delay is None:
                    raise LLMError("model connection failed") from exc
                time.sleep(delay)
                continue
            if response.status_code in RETRYABLE_STATUS and delay is not None:
                time.sleep(delay)
                continue
            if response.status_code >= 400:
                raise LLMError(f"model returned HTTP {response.status_code}")
            try:
                return response.json()["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise LLMError("unrecognized model response") from exc
        raise LLMError("model unavailable after retries")  # pragma: no cover


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def _extract_json(content: str) -> dict[str, Any]:
    text = _FENCE.sub("", (content or "").strip())
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError("model did not return JSON") from exc
    if not isinstance(value, dict):
        raise LLMError("model returned JSON that is not an object")
    return value


def build_grouping_model(settings: Settings):
    if settings.llm_provider == "openai":
        return OpenAICompatibleGroupingModel(settings)
    return FakeGroupingModel(settings.fake_llm_behavior)
