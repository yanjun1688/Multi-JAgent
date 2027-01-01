"""Small, explicit prompt-layer composer for Multi-JAgent agents.

Inspired by the layered prompt architecture used by coding agents:
- Claude Code keeps project instructions/CLAUDE.md outside the system prompt;
- Codex combines base instructions + developer instructions + AGENTS context;
- DSH registers ordered system-prompt sections per scope and adds runtime context
  as sourced conversation messages.

Multi's runtime is not a plugin framework. This module keeps the minimum useful
piece: named, ordered, independently removable text sections instead of one
opaque f-string.  The caller owns the content; the composer only orders and joins
non-empty sections deterministically.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class PromptSection:
    """One independently owned system-prompt layer."""

    name: str
    order: int
    text: str


def compose_prompt_sections(sections: Iterable[PromptSection]) -> str:
    """Normalize, order and join prompt layers by ``(order, name)``.

    Empty sections are dropped (the same way DSH skips empty instruction blocks).
    The order portion is explicit so a caller can remove a policy layer without
    renumbering every following f-string.
    """
    ordered = sorted((s for s in sections if s.text.strip()), key=lambda s: (s.order, s.name))
    return "\n\n".join(section.text.strip() for section in ordered)
