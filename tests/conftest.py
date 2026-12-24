# -*- coding: utf-8 -*-
# tests/conftest.py — 调度层单测公共 fixture:临时沙箱 cwd + run 级 config + 手工预置信封
# 测试只用合成数据(AGENTS.md 8.2),runs/{run_id}/ 全部资源落 pytest 临时目录,仓库零污染
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

RUN = "29991231_235959"  # 固定测试 run_id,仅存在于临时目录


def pytest_configure(config):
    config.addinivalue_line("markers", "real_llm: 真实 LLM 行为评价(需 DEEPSEEK_API_KEY + HARNESS_REAL_LLM=1,默认门禁离线跳过)")


def pytest_collection_modifyitems(config, items):
    """harness 评估层默认门禁跳过,HARNESS_EVAL=1 重跑(门禁口径 AGENTS.md 8.3,同源同改);
    评估证据已归档 HARNESS评估/证据,迭代门禁不重跑评估场景"""
    if os.environ.get("HARNESS_EVAL") == "1":
        return
    skip = pytest.mark.skip(reason="harness 评估层默认门禁跳过,HARNESS_EVAL=1 重跑")
    for item in items:
        if "harness" in Path(str(item.fspath)).parts:
            item.add_marker(skip)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """切 cwd 到临时目录,相对路径 runs/{run_id}/ 均落此处"""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def cfg(sandbox):
    """写 run 级 config,返回路径;默认超时 30 秒、重试上限 1。
    30 秒容纳满载时子进程解释器+依赖启动耗时(空闲约 2 秒,5 秒边界曾致负载型超时 flaky);
    超时语义用例显式钉 1 秒(test_tool_runner),全流程驱动自钉 60/120 秒,均不受默认值影响"""
    def _write(**overrides):
        c = {"tool_timeout_seconds": 30, "max_retries": 1}
        c.update(overrides)
        p = sandbox / "runs" / RUN / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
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