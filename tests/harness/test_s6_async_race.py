# -*- coding: utf-8 -*-
# tests/harness/test_s6_async_race.py — S6 异步竞态:前置分析未完成用户先确认 →
# 门控语义不变,不提前执行筛选(AGENTS.md 2.4:前置分析异步辅助,确认卡即时产出、分析后台执行)
import json
from pathlib import Path

from agents.scheduler import advance
from checks import write_evidence
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"


def test_s6_async_race(sandbox):
    """前置分析信封未生成时,用户先确认 → 仍须停在分析门(analysis_pending),不得提前执行"""
    from qwen_agent.tools.base import TOOL_REGISTRY
    from test_l2_workflow import _CLEAN_RULES, _confirm, _drive, _run_analysis, _update_cfg
    from tools.mocks.gen_synth_data import generate

    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    cfg["data"]["dict_file"] = paths["dict_file"]
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False))

    r = _drive(step_params={"column_role_infer": {"data_y": "synth_Y"}})
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])

    # 推进至拼表前清洗前置分析门:不跑分析,直接尝试确认 → 应仍停在 analysis_pending
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean" and r["analysis_pending"] is True

    # 先跑分析产信封(否则 _confirm 读不到信封),再立即写确认,不等分析结果
    _run_analysis("pre_join_clean")
    _confirm("analysis_pre_join_clean")
    r2 = _drive()
    # 确认后推进到 fst_var_select 前置分析门(清洗已完成),不提前执行筛选
    checks = {
        "gate_holds_after_confirm": (r2["state"] == "paused" and r2["step"] == "fst_var_select", r2),
        "analysis_pending_gate": (r2.get("analysis_pending") is True, r2),
    }
    write_evidence("s6_async_race", RUN, checks, {"entry": "scheduler.advance", "mode": "mock"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
