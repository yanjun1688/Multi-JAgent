from __future__ import annotations

from collections.abc import Callable

import pytest

from multijagent.config import Settings


@pytest.fixture
def make_settings(tmp_path) -> Callable[..., Settings]:
    def _make(**overrides) -> Settings:
        values = {
            "root": tmp_path,
            "data_dir": tmp_path / "data",
            "runs_dir": tmp_path / "runs",
            "provider": "demo",
            "model": "scripted-deskflow-v1",
            "deploy_port": 0,
            "max_rework_cycles": 2,
            "max_turns": 16,
        }
        values.update(overrides)
        return Settings(**values)

    return _make


@pytest.fixture
def settings(make_settings) -> Settings:
    return make_settings()
