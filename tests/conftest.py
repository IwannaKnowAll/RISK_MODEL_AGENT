# -*- coding: utf-8 -*-
# tests/conftest.py — 调度层单测公共 fixture:临时沙箱 cwd + run 级 config + 手工预置信封
# 测试只用合成数据(AGENTS.md 8.2),artifacts/errors/config 全落 pytest 临时目录,仓库零污染
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

RUN = "29991231_235959"  # 固定测试 run_id,仅存在于临时目录


def pytest_configure(config):
    config.addinivalue_line("markers", "real_llm: 真实 LLM 行为评价(需 DEEPSEEK_API_KEY + HARNESS_REAL_LLM=1,默认门禁离线跳过)")


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """切 cwd 到临时目录,相对路径 artifacts/errors/config 均落此处"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config" / "runs").mkdir(parents=True)
    return tmp_path


@pytest.fixture
def cfg(sandbox):
    """写 run 级 config,返回路径;默认超时 5 秒、重试上限 1"""
    def _write(**overrides):
        c = {"tool_timeout_seconds": 5, "max_retries": 1}
        c.update(overrides)
        p = sandbox / "config" / "runs" / f"{RUN}.json"
        p.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        return str(p)
    return _write


@pytest.fixture
def envelope(sandbox):
    """手工预置成功信封(信封即状态事实源),返回落库路径"""
    from tools.common.artifact import write_artifact

    def _make(step, results=None):
        return write_artifact(RUN, step, "tests/manual", params={}, status="success",
                              results=results if results is not None else {}, summary={})
    return _make