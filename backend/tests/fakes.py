"""Fake LLM clients so no test reaches an AI provider."""

from collections.abc import Callable
from dataclasses import dataclass, field

from app.services.converter.llm import ChatResult, Message
from app.services.settings import AIProfile


@dataclass
class FakeLLM:
    model: str
    reply: Callable[[list[Message]], str]
    calls: list[list[Message]] = field(default_factory=list)

    def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.1
    ) -> ChatResult:
        self.calls.append(messages)
        text = self.reply(messages)
        return ChatResult(text=text, tokens=100)


class FakeFactory:
    """Stands in for ``OpenAIChatClient``; records the profiles it was asked for."""

    def __init__(self, replies: dict[str, Callable[[list[Message]], str]]) -> None:
        self.replies = replies
        self.profiles: list[AIProfile] = []
        self.clients: dict[str, FakeLLM] = {}

    def __call__(self, profile: AIProfile) -> FakeLLM:
        self.profiles.append(profile)
        client = FakeLLM(profile.model, self.replies[profile.kind])
        self.clients[profile.kind] = client
        return client
