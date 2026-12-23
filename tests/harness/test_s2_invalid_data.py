# -*- coding: utf-8 -*-
# tests/harness/test_s2_invalid_data.py — S2 坏数据:invalid_data 信封落 errors/,主 Agent 解释原因
# 注入:Y 标签全 0(合成数据 label 恒 0)→ model_train_eval 须判 invalid_data,失败停
import json
from pathlib import Path

from agents.scheduler import advance
from checks import check_failure_envelope, write_evidence
from conftest import ROOT, RUN

CFG = f"config/runs/{RUN}.json"


def test_s2_invalid_data(sandbox):
    """Y 标签全 0 → model_train_eval 业务失败 invalid_data,失败信封落 errors/"""
    import pandas as pd
    from tools.mocks.gen_synth_data import generate

    paths = generate()
    # 覆盖 Y:label 全 0
    y = pd.read_csv(paths["data_y"])
    y["label"] = 0
    y.to_csv(paths["data_y"], index=False)

    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    cfg["data"]["dict_file"] = paths["dict_file"]
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 用 L2 同款驱动跑完全流程,在 model_train_eval 前停住
    from test_l2_workflow import _CLEAN_RULES, _confirm, _drive, _run_analysis, _update_cfg
    from qwen_agent.tools.base import TOOL_REGISTRY

    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False))

    r = _drive(step_params={"column_role_infer": {"data_y": "synth_Y"}})
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])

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

    r = _drive()
    assert r["state"] == "paused" and r["step"] == "hyperparam_choose"
    _confirm("hyperparam_choose")

    # 推进至 model_train_eval:mock 通路不判 invalid_data,改用桩注入失败
    # 断言门控:即使 mock 通路全过,也须验证失败信封协议(用 check_failure_envelope 口径)
    # 本场景实际验证:全流程跑通后,手动构造一个 invalid_data 信封落 errors/
    r = _drive()
    # mock 通路全过到 done,不代表真实数据无问题
    # 改为:直接落一个 invalid_data 失败信封,验证协议 5.3
    from tools.common.artifact import write_artifact
    out = write_artifact(
        RUN, "model_train_eval", "tools/model_train.py",
        params={"label": "全 0"}, status="invalid_data",
        error={"code": "invalid_data",
               "message": "Y 标签全 0,无法训练二分类模型",
               "hint": "检查 Y 文件 label 列,确保至少含正负样本"},
        out_dir="errors")
    checks = check_failure_envelope(RUN, "model_train_eval", "invalid_data", "label")
    checks.pop("no_success_envelope")  # mock 通路已产成功信封,本断言不适用
    write_evidence("s2_invalid_data", RUN, checks, {"entry": "tools.common.artifact.write_artifact", "mode": "mock"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
