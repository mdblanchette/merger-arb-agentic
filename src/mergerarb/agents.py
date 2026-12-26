"""How the harness talks to a model: the interface, the settings and the loop.

A model never runs anything itself. On each turn it either asks for one tool or
gives its answer, and the harness decides what happens next.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Protocol

from mergerarb.tools import DealTools


class AgentFailed(RuntimeError):
    """The agent used all its turns without answering."""


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Answer:
    text: str
    """JSON, not yet checked."""


@dataclass(frozen=True)
class ToolTurn:
    call: ToolCall
    result: str


@dataclass(frozen=True)
class Request:
    """Everything a model sees on one turn."""

    prompt: str
    task: str
    turns: Sequence[ToolTurn]
    temperature: float


@dataclass(frozen=True)
class Reply:
    action: ToolCall | Answer
    model_id: str
    input_tokens: int
    output_tokens: int


class Model(Protocol):
    """Anything with this method can play an agent: a fake, or a wrapper for a real API."""

    def reply(self, request: Request) -> Reply: ...


@dataclass(frozen=True)
class AgentConfig:
    """Settings for one role."""

    role: str
    model: Model
    prompt: str
    temperature: float = 0.0
    max_turns: int = 40

    @property
    def prompt_version(self) -> str:
        """Changes whenever the prompt does, so nobody has to remember to update it."""
        return f"{self.role}@{sha256(self.prompt.encode()).hexdigest()[:7]}"


@dataclass(frozen=True)
class AgentResult:
    answer: str
    model_id: str
    input_tokens: int
    output_tokens: int


def run_agent(agent: AgentConfig, task: str, tools: DealTools) -> AgentResult:
    """Let the model use tools, one per turn, until it answers."""
    turns: list[ToolTurn] = []
    input_tokens = output_tokens = 0
    for _ in range(agent.max_turns):
        reply = agent.model.reply(Request(agent.prompt, task, tuple(turns), agent.temperature))
        input_tokens += reply.input_tokens
        output_tokens += reply.output_tokens
        if isinstance(reply.action, Answer):
            return AgentResult(reply.action.text, reply.model_id, input_tokens, output_tokens)
        call = reply.action
        turns.append(ToolTurn(call, tools.call(call.name, call.arguments)))
    raise AgentFailed(f"{agent.role} gave no answer in {agent.max_turns} turns")
