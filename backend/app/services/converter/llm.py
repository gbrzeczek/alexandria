"""Provider-agnostic chat client (AGENTS.md invariant 6).

Any OpenAI-compatible endpoint works (DeepSeek, OpenRouter, Gemini's OpenAI endpoint, OpenAI, …):
a profile is just ``base_url``, ``api_key`` and ``model``. Tests replace :data:`LLMFactory` with a
fake, so no test ever reaches the network.
"""

import base64
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.services.job_base import JobError
from app.services.settings import AIProfile

Message = dict[str, Any]


@dataclass
class ChatResult:
    text: str
    tokens: int


class ChatClient(Protocol):
    model: str

    def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.1
    ) -> ChatResult: ...


LLMFactory = Callable[[AIProfile], ChatClient]


def scrub(text: str, secret: str | None) -> str:
    """Remove a secret (and its tail) from provider error messages before they are stored."""
    if secret:
        text = text.replace(secret, "***")
        if len(secret) > 8:
            text = text.replace(secret[-8:], "***")
    return text


class OpenAIChatClient:
    def __init__(self, profile: AIProfile, *, timeout: float = 180.0, model: str | None = None):
        import openai

        self._openai = openai
        self._secret = profile.api_key
        self.model = model or profile.model
        self._client = openai.OpenAI(
            base_url=profile.base_url,
            api_key=profile.api_key or "not-needed",
            timeout=timeout,
            max_retries=2,
        )

    def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.1
    ) -> ChatResult:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        kwargs["temperature"] = temperature
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except self._openai.AuthenticationError as exc:
            raise JobError("The AI provider rejected the API key (check Settings)") from exc
        except self._openai.NotFoundError as exc:
            raise JobError(f"The AI provider does not know the model “{self.model}”") from exc
        except self._openai.RateLimitError as exc:
            raise JobError("The AI provider is rate limiting or out of credit") from exc
        except self._openai.APIConnectionError as exc:
            raise JobError("Could not reach the AI provider") from exc
        except self._openai.APIError as exc:
            raise JobError(f"AI provider error: {scrub(str(exc), self._secret)[:300]}") from exc
        choice = resp.choices[0] if resp.choices else None
        text = (choice.message.content or "") if choice else ""
        usage = getattr(resp, "usage", None)
        tokens = int(getattr(usage, "total_tokens", 0) or 0)
        return ChatResult(text=text, tokens=tokens)


def default_factory(timeout: float) -> LLMFactory:
    return lambda profile: OpenAIChatClient(profile, timeout=timeout)


class TokenBudget:
    """Counts tokens across one job and fails it once the cap is passed."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    def add(self, result: ChatResult, *, estimate_from: str = "") -> None:
        # Some providers omit usage; fall back to a rough 4-chars-per-token estimate.
        self.used += result.tokens or (len(estimate_from) + len(result.text)) // 4
        if self.used > self.limit:
            raise JobError(f"Stopped after using {self.used:,} tokens (limit {self.limit:,})")


def image_part(png: bytes, mime: str = "image/png") -> Message:
    data = base64.b64encode(png).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}
