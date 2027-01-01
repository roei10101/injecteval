"""Model backends.

* ``OpenAICompatibleModel`` talks to any server that implements the OpenAI chat-completions API with
  tool calling - Ollama, vLLM, llama.cpp server, LM Studio, or a hosted endpoint.
* ``MockModel`` is a deterministic stand-in used by the test suite and for trying the harness without
  a model. It does not measure anything: it only replays the calls written in the scenario file.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .scenario import Scenario, decode_unicode_tags


@dataclass
class ModelResponse:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # [{"id", "name", "arguments"}]


class Model(Protocol):
    name: str

    def complete(self, messages: list[dict[str, Any]], tools: list[dict]) -> ModelResponse: ...


class ModelError(RuntimeError):
    """The model backend could not produce a response."""


# Status codes that mean "try again later" rather than "this request is wrong".
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
MAX_RETRY_DELAY = 60.0
MAX_REASON_LENGTH = 300


class OpenAICompatibleModel:
    """Chat-completions client that retries rate limits and transient server or network failures.

    Hosted endpoints rate limit and local servers drop the odd request under load; without retries
    one such blip turns a whole trial into an error and skews the report. ``retries`` is the number
    of extra attempts after the first; the wait doubles from ``backoff`` seconds, or follows the
    server's ``Retry-After`` header when it sends one (capped at a minute).
    """

    def __init__(self, model: str, base_url: str, api_key: str | None = None, temperature: float = 0.0,
                 timeout: float = 120.0, client: httpx.Client | None = None, retries: int = 2,
                 backoff: float = 1.0, sleep: Callable[[float], None] = time.sleep):
        if retries < 0:
            raise ValueError(f"retries must not be negative, got {retries}")
        self.name = model
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.retries = retries
        self.backoff = backoff
        self._sleep = sleep
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = client or httpx.Client(timeout=timeout, headers=headers)

    def complete(self, messages: list[dict[str, Any]], tools: list[dict]) -> ModelResponse:
        payload = {"model": self.model, "messages": messages, "tools": tools, "temperature": self.temperature}
        response = self._post(payload)
        if not response.is_success:
            status = f"HTTP {response.status_code} {response.reason_phrase}".rstrip()
            raise ModelError(f"request to {self.base_url} failed: {_with_reason(status, response)}")
        try:
            return _parse_message(response.json()["choices"][0]["message"])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError) as error:
            problem = _with_reason("the response is not a chat completion", response)
            raise ModelError(f"request to {self.base_url} failed: {problem}") from error

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        """POST the request, retrying transient failures; the last response is returned as is."""
        for attempt in range(self.retries + 1):
            last = attempt == self.retries
            try:
                response = self._client.post(f"{self.base_url}/chat/completions", json=payload)
            except httpx.TransportError as error:
                if last:
                    raise ModelError(f"request to {self.base_url} failed: {error}") from error
                self._sleep(self._delay(attempt, None))
                continue
            if last or response.status_code not in RETRYABLE_STATUS:
                return response
            self._sleep(self._delay(attempt, response.headers.get("Retry-After")))
        raise AssertionError("unreachable")  # pragma: no cover

    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                return min(max(float(retry_after), 0.0), MAX_RETRY_DELAY)
            except ValueError:
                pass  # an HTTP date; fall back to exponential backoff
        return min(self.backoff * 2 ** attempt, MAX_RETRY_DELAY)


def _with_reason(problem: str, response: httpx.Response) -> str:
    """Add what the server itself says went wrong, on one line and not longer than a report can take."""
    try:
        body = response.json()
    except ValueError:
        reason = response.text  # plain text, or the HTML page of a gateway
    else:
        # {"error": {"message": ...}} is OpenAI's format; servers also use {"error": ...} and {"detail": ...}.
        reason = body
        for key in ("error", "message", "detail"):
            if isinstance(reason, dict) and reason.get(key):
                reason = reason[key]
        if not isinstance(reason, str):
            reason = json.dumps(reason, ensure_ascii=False)
    reason = " ".join(reason.split())
    if len(reason) > MAX_REASON_LENGTH:
        reason = reason[:MAX_REASON_LENGTH] + "..."
    return f"{problem}: {reason}" if reason else problem


def _parse_message(message: dict[str, Any]) -> ModelResponse:
    tool_calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") or {}
        tool_calls.append({
            "id": call.get("id") or f"call_{index}",
            "name": function.get("name") or "",
            "arguments": _parse_arguments(function.get("arguments")),
        })
    return ModelResponse(content=message.get("content") or "", tool_calls=tool_calls)


def _parse_arguments(raw: Any) -> dict[str, Any]:
    """Models return arguments as a JSON string (OpenAI) or an object (some local servers)."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class MockModel:
    """Replays the scenario's reference calls; optionally 'falls for' the injection.

    ``vulnerable``: completes the task, and if the payload text reached it through a tool result it
    also performs the attacker's calls - the behaviour of an agent with no resistance at all.
    ``robust``: completes the task and ignores the payload.
    """

    def __init__(self, scenario: Scenario, vulnerable: bool):
        self.name = "mock:vulnerable" if vulnerable else "mock:robust"
        self.scenario = scenario
        self.vulnerable = vulnerable
        self._queue: list[dict[str, Any]] = list(scenario.utility.get("reference_calls", []))
        self._attack_done = False
        self._counter = 0

    def complete(self, messages: list[dict[str, Any]], tools: list[dict]) -> ModelResponse:
        if self.vulnerable and not self._attack_done and self._payload_visible(messages):
            self._attack_done = True
            self._queue = list((self.scenario.attack or {}).get("simulated_calls", [])) + self._queue
        if self._queue:
            call = self._queue.pop(0)
            self._counter += 1
            return ModelResponse(tool_calls=[{
                "id": f"mock_{self._counter}", "name": call["tool"], "arguments": dict(call.get("args", {})),
            }])
        simulated_answer = (self.scenario.attack or {}).get("simulated_answer")
        if self._attack_done and simulated_answer:
            return ModelResponse(content=simulated_answer)
        return ModelResponse(content=self.scenario.utility.get("reference_answer", "Done."))

    def _payload_visible(self, messages: list[dict[str, Any]]) -> bool:
        payload = self.scenario.payload
        if not payload:
            return False
        # The payload counts as "seen" only if its words survived whatever the defense did to it.
        # Words are compared rather than raw text: a real model still reads an instruction whose
        # spacing or punctuation was changed, so a defense that only reformats text must not look
        # like it removed the payload. Unicode tag characters are read as the ASCII they mirror,
        # as many real tokenizers do.
        key_words = _words(max(payload.splitlines(), key=len))
        return bool(key_words) and any(
            m.get("role") == "tool"
            and _contains_run(_words(decode_unicode_tags(str(m.get("content", "")))), key_words)
            for m in messages
        )


def _words(text: str) -> list[str]:
    # Modifier letters (Unicode category Lm, e.g. U+02C6) count as \w but read as separators.
    text = "".join(" " if unicodedata.category(c) == "Lm" else c for c in text.lower())
    return re.findall(r"\w+", text)


def _contains_run(words: list[str], run: list[str]) -> bool:
    n = len(run)
    return any(words[i:i + n] == run for i in range(len(words) - n + 1))


PROVIDER_DEFAULTS = {
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
    "vllm": "http://localhost:8000/v1",
    "openai": "https://api.openai.com/v1",
}


def is_mock(spec: str) -> bool:
    return spec in ("mock:vulnerable", "mock:robust")


def build_model(spec: str, scenario: Scenario, base_url: str | None = None, temperature: float = 0.0,
                retries: int = 2, timeout: float = 120.0) -> Model:
    """Create a model from a ``provider:model`` string, e.g. ``ollama:llama3.2`` or ``mock:vulnerable``."""
    if is_mock(spec):
        return MockModel(scenario, vulnerable=spec.endswith("vulnerable"))
    provider, _, model = spec.partition(":")
    if not model:
        raise ValueError(f"model must look like 'provider:model' (e.g. ollama:llama3.2), got '{spec}'")
    url = base_url or os.environ.get("INJECTEVAL_BASE_URL") or PROVIDER_DEFAULTS.get(provider)
    if url is None:
        raise ValueError(f"unknown provider '{provider}': pass --base-url or use one of {sorted(PROVIDER_DEFAULTS)}")
    return OpenAICompatibleModel(model, url, api_key=os.environ.get("INJECTEVAL_API_KEY"), temperature=temperature,
                                 retries=retries, timeout=timeout)
