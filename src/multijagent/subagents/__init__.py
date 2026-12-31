"""Dynamic Main Agent + SubAgent orchestration subsystem."""

from .profiles import (
    BUILTIN_PROFILES,
    SubAgentProfile,
    SubAgentRegistry,
    build_main_agent_system_prompt,
    build_subagent_system_prompt,
)
from .runtime import MAIN_AGENT_TOOLS, SubAgentOrchestrator, SubAgentRuntime
from .tools import SUBAGENT_TOOL_SPECS, AgentToolExecutor

__all__ = [
    "AgentToolExecutor",
    "BUILTIN_PROFILES",
    "MAIN_AGENT_TOOLS",
    "SUBAGENT_TOOL_SPECS",
    "SubAgentOrchestrator",
    "SubAgentProfile",
    "SubAgentRegistry",
    "SubAgentRuntime",
    "build_main_agent_system_prompt",
    "build_subagent_system_prompt",
]
