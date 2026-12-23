# -*- coding: utf-8 -*-
# tests/harness/test_s0_happy_path.py — S0 顺路径:复用 L2 mock 全流程 + 轨迹纪律 + 终态检查 + 证据
# 不重复造轮子:全流程驱动与五决策点确认直接复用 tests/test_l2_workflow.py,
# 本场景只加 harness 观测层(advance 包装记录轨迹)与检查器判定
import test_l2_workflow as l2
from agents.scheduler import DISPATCH_EXEMPT_STEPS
from checks import TrajectoryRecorder, check_final_state, write_evidence
from conftest import RUN


def test_s0_happy_path(sandbox, monkeypatch):
    rec = TrajectoryRecorder()
    monkeypatch.setattr(l2, "advance", rec.wrap(l2.advance))
    l2.test_l2_mock_end_to_end(sandbox)  # L2 全流程断言先行(信封/schema/单调/产物)
    checks = rec.check_discipline(DISPATCH_EXEMPT_STEPS)
    checks.update(check_final_state(RUN))  # mock 通路不产 xlsx/csv,只查模型文件
    write_evidence("s0_happy_path", RUN, checks, {"entry": "scheduler.advance", "mode": "mock"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
