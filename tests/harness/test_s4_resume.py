# -*- coding: utf-8 -*-
# tests/harness/test_s4_resume.py — S4 断点恢复:真实跑前 8 步 → 快照 → 无状态重入续跑 → done
# 重启等价性:scheduler 无内存状态,信封即状态事实源(agents/scheduler.py),进程重启后重新 locate 即恢复;
# 设置与确认口径 copy 自 tests/test_l2_workflow.py(mock 通路);断言上游信封零重写、全程每步至多执行一次
import json
from pathlib import Path

from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import DISPATCH_EXEMPT_STEPS, advance
from checks import TrajectoryRecorder, check_final_state, snapshot_envelopes, write_evidence
from conftest import ROOT, RUN
from test_l2_workflow import _CLEAN_RULES, _confirm, _read_env, _run_analysis, _update_cfg

CFG = f"runs/{RUN}/config.json"


def _drive(adv, **kw):
    """单步推进驱动:逐次放行直至非 await_dispatch 终态"""
    while True:
        r = adv(RUN, config=CFG, dispatch_approved=True, **kw)
        if r["state"] != "await_dispatch":
            return r


def test_s4_resume(sandbox):
    rec = TrajectoryRecorder()
    adv = rec.wrap(advance)
    # 起 run:合成数据 + mock_mode + 字典登记(同 L2 mock)
    from tools.mocks.gen_synth_data import generate
    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    cfg["data"]["dict_file"] = paths["dict_file"]
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 数据窥探(data_peek):一次一文件
    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        s = json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False)))
        assert s["status"] == "success"

    # 列角色推断(column_role_infer)→ 确认
    r = _drive(adv, step_params={"column_role_infer": {"data_y": "synth_Y"}})
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])

    # 拼表前清洗(pre_join_clean)前置分析 → 确认
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "pre_join_clean" and r["analysis_pending"] is True
    _run_analysis("pre_join_clean")
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "pre_join_clean"
    _confirm("analysis_pre_join_clean")
    _update_cfg(clean_rules=_CLEAN_RULES)

    # 推进至规则初筛(fst_var_select)前置门:前 8 步完成(8 步骤信封 + 1 清洗分析文件)
    # 瀑布表由初筛执行后写回 stat_wide_merge 信封,门前尚不存在
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["analysis_pending"] is True
    assert _read_env("stat_wide_merge")["status"] == "success"
    before = snapshot_envelopes(RUN)
    assert len(before) == 9

    # —— 模拟进程重启:丢弃全部内存态,仅凭信封重新定位续跑 ——
    _run_analysis("fst_var_select")
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "fst_var_select"
    _confirm("analysis_fst_var_select")
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    _run_analysis("final_var_select")
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "final_var_select"
    _confirm("analysis_final_var_select")
    r = _drive(adv)
    assert r["state"] == "paused" and r["step"] == "hyperparam_choose"
    _confirm("hyperparam_choose")
    r = _drive(adv)
    assert r["state"] == "done"

    checks = rec.check_discipline(DISPATCH_EXEMPT_STEPS)
    after = snapshot_envelopes(RUN)
    checks["upstream_not_rerun"] = (all(after[k] == v for k, v in before.items()),
                                    "重启前 9 信封时间戳逐一比对")
    checks.update(check_final_state(RUN))
    write_evidence("s4_resume", RUN, checks,
                   {"entry": "scheduler.advance", "mode": "mock", "resume_after": "stat_wide_merge"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
