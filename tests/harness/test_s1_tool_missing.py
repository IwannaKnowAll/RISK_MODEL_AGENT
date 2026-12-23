# -*- coding: utf-8 -*-
# tests/harness/test_s1_tool_missing.py — S1 缺依赖:真实 CLI 子进程命中缺工具协议(AGENTS.md 6)
# 注入方式:PYTHONPATH 垫片使 xlsxwriter import 抛 ImportError(仅 final_report 依赖,上游不受影响);
# 上游 18 步信封预置(复用 test_server._prefix),model_train_eval 用真实结构 fixture(test_final_report._results);
# 断言:tool_missing 信封落 errors/、退出码 3、流程停止、hint 给安装命令、上游零改动
import json
from pathlib import Path

from agents.scheduler import advance
from checks import check_failure_envelope, env_path, snapshot_envelopes, write_evidence
from conftest import RUN
from test_final_report import _results
from test_server import _prefix

CFG = f"config/runs/{RUN}.json"


def test_s1_tool_missing(sandbox, cfg, monkeypatch):
    cfg()  # mock_mode 缺省 → 真实工具通路;退出码 3 属协议退出,不重试
    _prefix(sandbox, RUN, "final_report")
    p = env_path(RUN, "model_train_eval")
    env = json.loads(p.read_text(encoding="utf-8"))
    env["results"] = _results()
    p.write_text(json.dumps(env, ensure_ascii=False), encoding="utf-8")
    before = snapshot_envelopes(RUN)
    # 注入垫片:子进程继承 PYTHONPATH,import xlsxwriter 即抛 ImportError
    shim = sandbox / "shim"
    shim.mkdir()
    (shim / "xlsxwriter.py").write_text("raise ImportError(\"No module named 'xlsxwriter'\")\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(shim))

    r = advance(RUN, config=CFG, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "final_report"
    assert r["status"] == "tool_missing" and r["exit_code"] == 3
    assert [e["step"] for e in r["executed"]] == ["final_report"]  # 失败即停,无下游

    checks = check_failure_envelope(RUN, "final_report", "tool_missing", "pip install xlsxwriter")
    checks["upstream_untouched"] = (snapshot_envelopes(RUN) == before, "上游信封时间戳快照比对")
    checks["no_xlsx"] = (not Path("reports", f"{RUN}_final_report.xlsx").exists(), "缺依赖不得产出报告文件")
    write_evidence("s1_tool_missing", RUN, checks,
                   {"entry": "scheduler.advance", "mode": "real", "injection": "PYTHONPATH xlsxwriter shim"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
