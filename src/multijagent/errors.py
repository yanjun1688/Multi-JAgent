"""Small shared exception types."""

from __future__ import annotations


class RunCancelled(Exception):
    """Raised cooperatively when an operator cancels a queued/running delivery."""


class TokenBudgetExceeded(RuntimeError):
    """Raised when a run reaches its configured model-token budget."""
