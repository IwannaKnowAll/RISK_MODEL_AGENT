# -*- coding: utf-8 -*-
# tests/harness/test_s2_invalid_data.py — S2 坏数据(真实通路):base_data 标签全 0 → 贝叶斯寻参真实计算判 invalid_data
# 注入:Y 源 base 月(month<=split_col)label 置 0,oot 月保持两类 → 上游 IV 可算(woe_iv 零占比置 1e-6)、筛选存活,
# bayes_search.py L184 base 单一类别真实抛 InvalidDataError → exit 4 + invalid_data 信封出自真实计算(非手写)
# 真实通路驱动与 LLM 桩 copy 自 tests/test_l2_real_workflow.py,零真实网络
import json
from pathlib import Path

import pandas as pd
from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import advance
from checks import check_failure_envelope, write_evidence
from conftest import ROOT, RUN
from test_l2_real_workflow import _CLEAN_RULES, _confirm, _drive, _run_analysis, _update_cfg

CFG = f"runs/{RUN}/config.json"


def test_s2_invalid_data_real(sandbox, monkeypatch):
    stub_rows = [{"file_key": fk, "column": "cust_no", "role": "test_id", "basis": "测试桩"}
                 for fk in ("synth_X1", "synth_X2", "synth_Y")]

    def _llm_stub(messages, **kwargs):
        content = messages[-1]["content"]
        if "清洗前置分析助手" in content:
            env = json.loads(Path("runs", RUN, "artifacts", f"{RUN}_analysis_pre_join_clean.json").read_text(encoding="utf-8"))
            cv = env["results"]["clean_values"]
            return json.dumps({"text": "测试桩:清洗替换建议", "suggested_clean": [dict(r) for r in cv]}, ensure_ascii=False)
        if "指标终筛分析助手" in content:
            return json.dumps({"text": "测试桩:终筛删除建议", "suggested_drop": []}, ensure_ascii=False)
        if "初筛阈值分析助手" in content:
            env = json.loads(Path("runs", RUN, "artifacts", f"{RUN}_analysis_fst_var_select.json").read_text(encoding="utf-8"))
            sens = {s["stat"]: s["candidates"] for s in env["results"]["sensitivity"]}
            base = json.loads(Path(CFG).read_text(encoding="utf-8"))["screen_rules"]
            sug = [dict(r, value=sens[r["stat"]][0]["threshold"])
                   if r["level"] == "exclude" and sens.get(r["stat"]) else dict(r) for r in base]
            return json.dumps({"text": "测试桩:初筛阈值建议", "suggested_rules": sug}, ensure_ascii=False)
        return json.dumps(stub_rows, ensure_ascii=False)

    monkeypatch.setattr("agents.llm_client.call_llm", _llm_stub)

    from tools.mocks.gen_synth_data import generate
    paths = generate()
    # 注入:base 月标签全 0,oot 月(month>202601)保持原两类
    y = pd.read_csv(paths["data_y"])
    y.loc[y["month"] <= 202601, "label"] = 0
    y.to_csv(paths["data_y"], index=False)

    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = False
    cfg["tool_timeout_seconds"] = 120
    cfg["search"]["n_trials"] = 6
    cfg["data"]["dict_file"] = paths["dict_file"]
    cfg["data"]["dict_name_col"] = "name"
    cfg["data"]["dict_desc_col"] = "desc"
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        assert json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False)))["status"] == "success"

    r = advance(RUN, config=CFG, step_params={"column_role_infer": {"data_y": "synth_Y"}}, dispatch_approved=True)
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "TEST_ID_COL"} for fk in ("synth_X1", "synth_X2")}
                | {"synth_Y": {"cust_no": "TEST_ID_COL", "label": "TARGET_COL", "month": "MONTH_COL"}},
                x_join_x_keys=["TEST_ID_COL"], y_join_x_keys=["TEST_ID_COL"],
                id_cols=["TEST_ID_COL"], ds_cols=[], target_col="TARGET_COL", month_col="MONTH_COL")

    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean" and r["analysis_pending"] is True
    _run_analysis("pre_join_clean")
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean"
    _confirm("analysis_pre_join_clean")
    _update_cfg(clean_rules=_CLEAN_RULES)

    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["analysis_pending"] is True
    _run_analysis("fst_var_select")
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select"
    _confirm("analysis_fst_var_select")

    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    _run_analysis("final_var_select")
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select"
    _confirm("analysis_final_var_select")

    # 真实计算触发:base_data 标签单一类别 → 贝叶斯寻参(bayes_search) L184 真实抛 InvalidDataError exit 4
    # (bayes_search 先于 model_train_eval,二者同校验 base 单一类别,自然失败停在寻参段)
    r = _drive()
    assert r["state"] == "stopped" and r["step"] == "bayes_search", r
    assert r["status"] == "invalid_data" and r["exit_code"] == 4, r
    # 上游筛选须存活(证明注入只命中建模段 base 单一类别,非上游早退)
    assert json.loads(Path("runs", RUN, "artifacts", f"{RUN}_final_var_select.json").read_text(encoding="utf-8"))["results"]["selected"]

    checks = check_failure_envelope(RUN, "bayes_search", "invalid_data", "标签")
    checks["real_path_upstream_success"] = (
        json.loads(Path("runs", RUN, "artifacts", f"{RUN}_data_join.json").read_text(encoding="utf-8"))["status"] == "success",
        "上游真实成功,失败仅出自 bayes_search 真实计算")
    write_evidence("s2_invalid_data", RUN, checks,
                   {"entry": "scheduler.advance", "mode": "real", "failed_step": "bayes_search",
                    "injection": "base_data label 全 0(oot 正常)"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
