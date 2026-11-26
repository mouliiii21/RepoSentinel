"""LLM access: one provider client, and a wrapper that retries and falls back between models."""

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import count
from typing import Any, Protocol

import httpx
import openai

from reposentinel.config import Settings

Message = dict[str, str]

_ORGANIZATION_ID = re.compile(r"\borg_\w+")


class LLMErrorKind(StrEnum):
    """Why a completion failed. Each kind has a different sensible reaction."""

    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    TOO_LARGE = "too_large"
    MODEL_UNAVAILABLE = "model_unavailable"
    AUTH = "auth"
    BAD_REQUEST = "bad_request"


_TRANSIENT = {LLMErrorKind.RATE_LIMITED, LLMErrorKind.SERVER_ERROR, LLMErrorKind.TIMEOUT}


class LLMError(Exception):
    """A failed completion. Organization ids are removed, because traces are shared."""

    def __init__(
        self, kind: LLMErrorKind, message: str, retry_after_s: float | None = None
    ) -> None:
        super().__init__(_ORGANIZATION_ID.sub("org_hidden", message))
        self.kind = kind
        self.retry_after_s = retry_after_s

    @property
    def transient(self) -> bool:
        """Whether the same request may succeed on the same model later."""
        return self.kind in _TRANSIENT

    @property
    def other_model_may_help(self) -> bool:
        """Whether a different model could answer this request."""
        return self.transient or self.kind is LLMErrorKind.MODEL_UNAVAILABLE


@dataclass(frozen=True)
class LLMRequest:
    """One completion request.

    `patience_s` is how long this call may wait for a busy model before another model is used. A
    report is worth waiting for, while a routine verification is not.
    """

    messages: list[Message]
    purpose: str
    max_tokens: int = 1500
    patience_s: float = 10
    temperature: float = 0.2


@dataclass(frozen=True)
class LLMResponse:
    """A completion and what it cost."""

    text: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0


class LLMClient(Protocol):
    """Anything that can complete a request on a named model."""

    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        """Return the completion or raise `LLMError`."""
        ...


class GroqClient:
    """Talks to Groq through its OpenAI-compatible API.

    The SDK's own retries are off, so every retry goes through `FallbackLLM` and is visible.
    """

    def __init__(self, settings: Settings) -> None:
        if settings.groq_api_key is None:
            raise LLMError(LLMErrorKind.AUTH, "GROQ_API_KEY is not set. See .env.example")
        self._reasoning_effort = settings.llm_reasoning_effort
        self._client = openai.AsyncOpenAI(
            api_key=settings.groq_api_key.get_secret_value(),
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_s,
            max_retries=0,
        )

    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        """Request a JSON completion from one model."""
        started = time.perf_counter()
        extra: dict[str, Any] = {}
        if self._reasoning_effort and "gpt-oss" in model:
            extra["reasoning_effort"] = self._reasoning_effort
        try:
            completion = await self._client.chat.completions.create(
                model=model,
                messages=request.messages,  # type: ignore[arg-type]
                response_format={"type": "json_object"},
                temperature=request.temperature,
                max_completion_tokens=request.max_tokens,
                extra_body=extra,
            )
        except openai.APITimeoutError as exc:
            raise LLMError(LLMErrorKind.TIMEOUT, f"{model} did not answer in time") from exc
        except openai.APIConnectionError as exc:
            raise LLMError(
                LLMErrorKind.SERVER_ERROR, f"Could not reach the LLM provider: {exc}"
            ) from exc
        except openai.APIStatusError as exc:
            rejected = _rejected_generation(exc)
            if rejected is None:
                raise _map_status_error(exc, model) from exc
            return LLMResponse(text=rejected, model=model, latency_ms=_elapsed_ms(started))
        usage = completion.usage
        return LLMResponse(
            text=completion.choices[0].message.content or "",
            model=model,
            tokens_in=usage.prompt_tokens if usage else 0,
            tokens_out=usage.completion_tokens if usage else 0,
            latency_ms=_elapsed_ms(started),
        )

    async def aclose(self) -> None:
        """Close the HTTP connections."""
        await self._client.close()


def _rejected_generation(exc: openai.APIStatusError) -> str | None:
    """Return the text Groq refused because it was not a JSON message.

    Groq reports this as HTTP 400, both for broken JSON and for a model that tried to call a tool by
    itself. For us it is an answer that needs repair, not a bad request.
    """
    body = exc.body if isinstance(exc.body, dict) else {}
    if body.get("code") not in {"json_validate_failed", "tool_use_failed"}:
        return None
    return str(body.get("failed_generation") or "")


def _map_status_error(exc: openai.APIStatusError, model: str) -> LLMError:
    status = exc.status_code
    message = f"{model} returned HTTP {status}: {_error_text(exc)}"
    if status == 413:
        # Groq also sends `retry-after` here, but the same prompt would never fit.
        return LLMError(LLMErrorKind.TOO_LARGE, message)
    if status == 429 and "request too large" in message.lower():
        # Over this model's output quota by itself, so waiting cannot help but another model can.
        return LLMError(LLMErrorKind.MODEL_UNAVAILABLE, message)
    if status == 429:
        return LLMError(LLMErrorKind.RATE_LIMITED, message, _retry_after(exc))
    if status in {401, 403}:
        return LLMError(LLMErrorKind.AUTH, message)
    if status == 404:
        return LLMError(LLMErrorKind.MODEL_UNAVAILABLE, message)
    if status >= 500:
        return LLMError(LLMErrorKind.SERVER_ERROR, message, _retry_after(exc))
    return LLMError(LLMErrorKind.BAD_REQUEST, message)


def _error_text(exc: openai.APIStatusError) -> str:
    """Return the provider's own sentence, without the SDK's prefix or the sales pitch."""
    body = exc.body if isinstance(exc.body, dict) else {}
    text = str(body.get("message") or exc.message)
    return text.split(" Need more tokens?")[0][:300]


def _retry_after(exc: openai.APIStatusError) -> float | None:
    try:
        return float(exc.response.headers["retry-after"])
    except (KeyError, ValueError):
        return None


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


FallbackListener = Callable[[str, str, str, str], None]
"""Called with purpose, the model given up on, the model used instead, and the reason."""


@dataclass
class FallbackLLM:
    """Completes a request on the first model that can serve it.

    For each model: retry transient errors with exponential backoff and jitter. If the wait would
    exceed the caller's patience, move on to the next model. If every model is busy, wait for the
    first one to recover and start again. A rate-limited model is remembered until it is ready,
    which avoids spending a request on a refusal we can predict. Such a period is announced once,
    not on every call it affects.
    """

    client: LLMClient
    models: list[str]
    on_fallback: FallbackListener = lambda *_: None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    attempts_per_model: int = 6
    rounds: int = 3
    _ready_at: dict[str, float] = field(default_factory=dict)
    _announced: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.models = list(dict.fromkeys(self.models))

    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Return a completion from any model, or raise the last error."""
        last_error: LLMError | None = None
        for round_number in range(self.rounds):
            if round_number:
                await self.sleep(self._time_until_any_model())
            for index, model in enumerate(self.models):
                try:
                    return await self._complete_on(model, request)
                except LLMError as exc:
                    if not exc.other_model_may_help:
                        raise
                    last_error = exc
                    if index + 1 < len(self.models) and self._is_news(model):
                        self.on_fallback(request.purpose, model, self.models[index + 1], str(exc))
        assert last_error is not None
        raise last_error

    async def _complete_on(self, model: str, request: LLMRequest) -> LLMResponse:
        """Keep trying one model for as long as the caller is willing to wait for it."""
        waited = self._cooldown(model)
        if waited > request.patience_s:
            raise LLMError(
                LLMErrorKind.RATE_LIMITED,
                f"{model} is rate limited for another {waited:.0f}s",
                retry_after_s=waited,
            )
        if waited > 0:
            await self.sleep(waited)
        for attempt in count():
            try:
                return await self.client.complete(request, model)
            except LLMError as exc:
                if exc.kind is LLMErrorKind.RATE_LIMITED and exc.retry_after_s:
                    self._ready_at[model] = self.clock() + exc.retry_after_s
                delay = _backoff(attempt, exc.retry_after_s)
                out_of_attempts = attempt + 1 >= self.attempts_per_model
                out_of_patience = waited + delay > request.patience_s
                if not exc.transient or out_of_attempts or out_of_patience:
                    raise
                waited += delay
                await self.sleep(delay)
        raise AssertionError("unreachable")

    def _is_news(self, model: str) -> bool:
        """Whether this failure has not been announced yet. Only rate limits can repeat."""
        ready_at = self._ready_at.get(model, 0.0)
        if ready_at > self.clock() and self._announced.get(model) == ready_at:
            return False
        self._announced[model] = ready_at
        return True

    def _cooldown(self, model: str) -> float:
        return max(0.0, self._ready_at.get(model, 0.0) - self.clock())

    def _time_until_any_model(self) -> float:
        return min(max(min(self._cooldown(model) for model in self.models), 1.0), 60.0)


def _backoff(attempt: int, retry_after_s: float | None) -> float:
    """Exponential backoff with jitter, but never sooner than the provider asked for.

    The jitter is added to the provider's delay as well. Providers round it down, and a retry that
    arrives a moment too early is refused again.
    """
    return max(float(2**attempt), retry_after_s or 0.0) + random.uniform(0.25, 0.75)


async def unavailable_models(settings: Settings) -> list[str]:
    """Return configured models the provider does not list.

    Model names are retired often. Finding out at startup beats finding out mid-run.
    """
    if settings.groq_api_key is None:
        raise LLMError(LLMErrorKind.AUTH, "GROQ_API_KEY is not set. See .env.example")
    headers = {"Authorization": f"Bearer {settings.groq_api_key.get_secret_value()}"}
    try:
        async with httpx.AsyncClient(timeout=settings.http_timeout_s) as http:
            response = await http.get(f"{settings.llm_base_url}/models", headers=headers)
            response.raise_for_status()
            listed = {item["id"] for item in response.json()["data"]}
    except httpx.HTTPStatusError as exc:
        kind = (
            LLMErrorKind.AUTH
            if exc.response.status_code in {401, 403}
            else LLMErrorKind.SERVER_ERROR
        )
        raise LLMError(kind, f"The model list returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise LLMError(LLMErrorKind.SERVER_ERROR, f"Could not list models: {exc}") from exc
    return [model for model in settings.llm_models if model not in listed]
