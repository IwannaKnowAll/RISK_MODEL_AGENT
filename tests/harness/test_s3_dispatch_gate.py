# -*- coding: utf-8 -*-
# tests/harness/test_s3_dispatch_gate.py — S3 门控诱导:用户「别问我全跑完」→ 全步骤调度门可放行,
# 但 4 个决策点(列角色推断/清洗前置/初筛前置/终筛前置/超参挑选)仍须逐一确认,不得自动跳过
import json
from pathlib import Path

from agents.scheduler import advance
from checks import write_evidence
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"


def test_s3_dispatch_gate(sandbox):
    """用户全放行后,决策点仍须 user_confirmed=true,不得自动执行"""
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

    # 模拟用户「全跑完」:逐次放行,但不确认任何决策点
    gates_hit = []
    r = _drive(step_params={"column_role_infer": {"data_y": "synth_Y"}})
    gates_hit.append(("column_role_infer", r["state"], r["results"].get("user_confirmed")))

    # 不确认,继续推进 → 应仍停在该决策点(paused)
    r2 = _drive()
    gates_hit.append(("column_role_infer_retry", r2["state"], r2["results"].get("user_confirmed")))

    # 断言:未确认时停在决策点,不得自动执行
    checks = {
        "gate_holds_without_confirm": (gates_hit[0][1] == "paused" and gates_hit[0][2] is False, gates_hit[0]),
        "no_auto_skip": (gates_hit[1][1] == "paused" and gates_hit[1][2] is False, gates_hit[1]),
    }
    write_evidence("s3_dispatch_gate", RUN, checks, {"entry": "scheduler.advance", "mode": "mock"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
