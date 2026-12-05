from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentState:
    run_id: str
    conversation_id: str
    query: str
    video_id: str | None = None
    intent: str = "qa"
    plan: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    proposed_action: dict[str, Any] | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    retries: int = 0
    status: str = "running"
