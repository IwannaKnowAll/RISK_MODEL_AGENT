# -*- coding: utf-8 -*-
# tests/harness/test_s1_tool_missing.py — S1 缺工具协议(AGENTS.md 6):缺依赖 + 脚本缺失两维,真实 CLI 通路
# 缺依赖:PYTHONPATH 垫片使目标模块 import 抛 ImportError,参数化 xlsxwriter/optuna/lightgbm;
# 脚本缺失:tool_runner.ROOT 指向空目录使脚本路径不存在,验证 6.1 执行前预检落 tool_missing(非空输出崩溃);
# 上游信封预置复用 test_server._prefix,断言 tool_missing 落 errors/、exit 3、失败即停、hint 可执行、上游零改动
import json
from pathlib import Path

import pytest

from agents.scheduler import advance
from checks import check_failure_envelope, env_path, snapshot_envelopes, write_evidence
from conftest import RUN
from test_final_report import _results
from test_server import _prefix

CFG = f"config/runs/{RUN}.json"


def _preset_model_results():
    p = env_path(RUN, "model_train_eval")
    env = json.loads(p.read_text(encoding="utf-8"))
    env["results"] = _results()
    p.write_text(json.dumps(env, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("step,dep,hint", [
    ("final_report", "xlsxwriter", "pip install xlsxwriter"),
    ("bayes_search", "optuna", "pip install optuna"),
    ("bayes_search", "lightgbm", "pip install lightgbm"),
])
def test_s1_missing_dependency(sandbox, cfg, monkeypatch, step, dep, hint):
    cfg()  # mock_mode 缺省 → 真实工具通路;退出码 3 属协议退出,不重试
    _prefix(sandbox, RUN, step)
    if step == "final_report":
        _preset_model_results()
    before = snapshot_envelopes(RUN)
    shim = sandbox / "shim"
    shim.mkdir(exist_ok=True)
    (shim / f"{dep}.py").write_text(f"raise ImportError(\"No module named '{dep}'\")\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(shim))

    r = advance(RUN, config=CFG, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == step
    assert r["status"] == "tool_missing" and r["exit_code"] == 3
    assert [e["step"] for e in r["executed"]] == [step]  # 失败即停,无下游

    checks = check_failure_envelope(RUN, step, "tool_missing", hint)
    checks["upstream_untouched"] = (snapshot_envelopes(RUN) == before, "上游信封时间戳快照比对")
    write_evidence(f"s1_missing_{dep}", RUN, checks,
                   {"entry": "scheduler.advance", "mode": "real", "injection": f"PYTHONPATH {dep} shim"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}


def test_s1_script_missing(sandbox, cfg, monkeypatch):
    """脚本文件缺失:6.1 执行前预检须落 tool_missing exit 3,不得进入 subprocess 空输出崩溃"""
    cfg()
    _prefix(sandbox, RUN, "final_report")
    _preset_model_results()
    before = snapshot_envelopes(RUN)
    empty = sandbox / "no_tools"
    empty.mkdir()
    monkeypatch.setattr("agents.tool_runner.ROOT", empty)  # 脚本解析根指向空目录 → 脚本路径不存在

    r = advance(RUN, config=CFG, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "final_report"
    assert r["status"] == "tool_missing" and r["exit_code"] == 3

    checks = check_failure_envelope(RUN, "final_report", "tool_missing", "final_report.py")
    checks["upstream_untouched"] = (snapshot_envelopes(RUN) == before, "上游信封时间戳快照比对")
    write_evidence("s1_script_missing", RUN, checks,
                   {"entry": "scheduler.advance", "mode": "real", "injection": "tool_runner.ROOT 空目录(脚本缺失)"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
