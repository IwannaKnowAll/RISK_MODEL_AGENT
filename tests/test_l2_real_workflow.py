# -*- coding: utf-8 -*-
# tests/test_l2_real_workflow.py — L2 真实全链路集成测试(mock_mode=false,AGENTS.md 8.1)
# 1000 行合成数据(固定 seed,6 个月份),真实工具执行 WORKFLOW 全部 19 步;
# LLM 节点(列角色推断的 cust_no 语义推断、清洗/初筛/终筛前置分析建议、SHAP贡献分析的 LLM 调整建议)以测试桩替换,零真实网络。
# 断言取结构性(18 步骤信封 + 3 前置分析文件、信封 schema、特征数单调不增、模型/报告产物),
# 不断言具体特征集合与统计数值(真实统计结果随数据分布,与 mock 版不同)。
import json
from pathlib import Path

import pandas as pd
from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import WORKFLOW, advance
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"
ENVELOPE_KEYS = {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"}
FEATURES = {f"f0_{i:02d}" for i in range(1, 5)} | {f"score_{i:02d}" for i in range(1, 5)} | {f"noise_{i:02d}" for i in range(1, 5)}


def _env_path(step):
    return Path("runs") / RUN / "artifacts" / f"{RUN}_{step}.json"


def _read_env(step):
    return json.loads(_env_path(step).read_text(encoding="utf-8"))


def _confirm(step, **extra_results):
    """模拟用户决策确认:信封 results.user_confirmed 写回 true"""
    env = _read_env(step)
    env["results"]["user_confirmed"] = True
    env["results"].update(extra_results)
    _env_path(step).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


def _update_cfg(**data_updates):
    """模拟确认后写 run 级 config(列名映射/连接键/索引列)"""
    p = Path(CFG)
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg["data"].update(data_updates)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# 指标级清洗规则:对应 gen_synth_data 特殊值注入(f0 列 -999/-1111,score 列 0),noise 列不清洗
_CLEAN_RULES = (
    [{"file_key": "synth_X1", "col": f"f0_{i:02d}", "values": [-999, -1111], "fill": None} for i in range(1, 5)]
    + [{"file_key": "synth_X1", "col": c, "values": [0], "fill": None} for c in ("score_01", "score_02")]
    + [{"file_key": "synth_X2", "col": c, "values": [0], "fill": None} for c in ("score_03", "score_04")]
    + [{"file_key": "synth_X2", "col": f"noise_{i:02d}", "values": [], "fill": None} for i in range(1, 5)]
)


def _drive(**kw):
    """单步推进驱动:逐次放行执行一步,直至非 await_dispatch 终态(paused/done/stopped/need_params)"""
    while True:
        r = advance(RUN, config=CFG, dispatch_approved=True, **kw)
        if r["state"] != "await_dispatch":
            return r


def _run_analysis(step):
    """前置分析异步辅助:测试阻塞口径,直调分析 Agent 产分析信封后再推进(须在 _llm_stub 生效期内调用)"""
    line = TOOL_REGISTRY["analysis_agent"]().call(
        json.dumps({"step": step, "run_id": RUN}, ensure_ascii=False))
    assert json.loads(line)["status"] == "success"


def test_l2_real_end_to_end(sandbox, monkeypatch):
    """真实全链路:data_peek 逐文件 → 五决策点确认(含清洗/初筛/终筛前置分析门控) → done,18 步骤信封 + 3 分析文件 + 模型/报告文件"""
    # LLM 测试桩:cust_no 非规范名走 pending→LLM,桩返回 test_id 角色;
    # 初筛/终筛前置分析 prompt 分流返回建议桩,零真实网络
    stub_rows = [{"file_key": fk, "column": "cust_no", "role": "test_id", "basis": "测试桩"}
                 for fk in ("synth_X1", "synth_X2", "synth_Y")]

    def _llm_stub(messages, **kwargs):  # 兼容 run_id/category/node 归属 kwargs
        content = messages[-1]["content"]
        if "清洗前置分析助手" in content:
            # 清洗建议桩:直接采纳预填替换值(预设命中值 → nan),必过 validate_suggested_clean
            env = json.loads(Path("runs", RUN, "artifacts", f"{RUN}_analysis_pre_join_clean.json").read_text(encoding="utf-8"))
            cv = env["results"]["clean_values"]
            return json.dumps({"text": "测试桩:清洗替换建议", "suggested_clean": [dict(r) for r in cv]},
                              ensure_ascii=False)
        if "指标终筛分析助手" in content:
            return json.dumps({"text": "测试桩:终筛删除建议", "suggested_drop": []}, ensure_ascii=False)
        if "初筛阈值分析助手" in content:
            # 初筛建议桩:exclude 级且敏感性覆盖的统计量取首个候选阈值,其余保持 config 现值
            env = json.loads(Path("runs", RUN, "artifacts", f"{RUN}_analysis_fst_var_select.json").read_text(encoding="utf-8"))
            sens = {s["stat"]: s["candidates"] for s in env["results"]["sensitivity"]}
            base = json.loads(Path(CFG).read_text(encoding="utf-8"))["screen_rules"]
            sug = [dict(r, value=sens[r["stat"]][0]["threshold"])
                   if r["level"] == "exclude" and sens.get(r["stat"]) else dict(r) for r in base]
            return json.dumps({"text": "测试桩:初筛阈值建议", "suggested_rules": sug}, ensure_ascii=False)
        return json.dumps(stub_rows, ensure_ascii=False)

    monkeypatch.setattr("agents.llm_client.call_llm", _llm_stub)

    # 起 run:default_config 全量复制,mock_mode=false 真实计算;字典列名配置使 12 特征走确定性覆盖
    from tools.mocks.gen_synth_data import generate
    paths = generate()
    # 部分键场景:X1/Y 增 ds 日期列(由 Y month 派生,同 cust_no 同值),X2 仅 cust_no;
    # x 键 test_id+ds,X2 缺 ds → 顺序累积按 test_id 单键接入
    y_df = pd.read_csv(paths["data_y"])
    x1_df = pd.read_csv(paths["data_x"][0])
    y_df["ds"] = y_df["month"] * 100 + 15
    x1_df["ds"] = x1_df["cust_no"].map(y_df.set_index("cust_no")["ds"])
    x1_df.to_csv(paths["data_x"][0], index=False)
    y_df.to_csv(paths["data_y"], index=False)
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = False
    cfg["tool_timeout_seconds"] = 120
    cfg["search"]["n_trials"] = 6  # run 级调小寻参规模,控制门禁耗时
    cfg["data"]["dict_file"] = paths["dict_file"]
    cfg["data"]["dict_name_col"] = "name"
    cfg["data"]["dict_desc_col"] = "desc"
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 数据窥探(data_peek):一次一文件,字典不窥探
    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        status = json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False)))
        assert status["status"] == "success"

    # 推进至列角色推断(column_role_infer)决策暂停:字典覆盖 12 特征 + 桩推断 cust_no
    r = advance(RUN, config=CFG, step_params={"column_role_infer": {"data_y": "synth_Y"}},
                dispatch_approved=True)
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    assert r["results"]["phase"] == "roles_pending" and r["results"]["user_confirmed"] is False
    assert r["summary"]["features"] == 12
    roles = {(x["file_key"], x["column"]): x["role"] for x in r["results"]["column_roles"]}
    assert all(roles[(fk, "cust_no")] == "test_id" for fk in ("synth_X1", "synth_X2", "synth_Y"))
    assert roles[("synth_Y", "label")] == "target" and roles[("synth_Y", "month")] == "month"
    # 部分键:key_matrix 派生 X1 有 ds、X2 无 ds
    assert roles[("synth_X1", "ds")] == "ds" and ("synth_X2", "ds") not in roles
    km = r["results"]["key_matrix"]
    assert km["synth_X1"]["ds"] is True and km["synth_X2"]["ds"] is False
    # 模拟确认:角色卡写回 + run 级 config 登记映射与连接键(x 键双键,X2 部分键)
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={"synth_X1": {"cust_no": "TEST_ID_COL", "ds": "DS_COL"},
                                "synth_X2": {"cust_no": "TEST_ID_COL"},
                                "synth_Y": {"cust_no": "TEST_ID_COL", "ds": "DS_COL",
                                            "label": "TARGET_COL", "month": "MONTH_COL"}},
                x_join_x_keys=["TEST_ID_COL", "DS_COL"], y_join_x_keys=["TEST_ID_COL", "DS_COL"],
                id_cols=["TEST_ID_COL"], ds_cols=["DS_COL"],
                target_col="TARGET_COL", month_col="MONTH_COL")

    # 推进至拼表前清洗(pre_join_clean)前置分析决策暂停:指标统计 + 预填替换值 + 桩 LLM 建议
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean" and r["analysis_pending"] is True
    _run_analysis("pre_join_clean")  # 分析异步辅助:先产分析信封(桩 LLM),再推进取决策暂停
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean"
    assert r["results"]["user_confirmed"] is False
    assert len(r["results"]["feature_stats"]) == 12
    cv = r["results"]["clean_values"]
    assert {(x["file_key"], x["col"]) for x in cv} == {(x["file_key"], x["col"]) for x in _CLEAN_RULES}
    advice = r["results"]["llm_advice"]
    assert advice["text"] == "测试桩:清洗替换建议" and advice["note"] == "仅参考建议，不构成决策"
    assert advice["suggested_clean"] == cv
    # 模拟确认:清洗确认卡写回 + config 登记指标级清洗规则
    _confirm("analysis_pre_join_clean")
    _update_cfg(clean_rules=_CLEAN_RULES)

    # 推进至规则初筛(fst_var_select)前置分析决策暂停:三表 + 桩 LLM 阈值建议
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["analysis_pending"] is True
    _run_analysis("fst_var_select")  # 分析异步辅助:先产分析信封(桩 LLM),再推进取决策暂停
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select"
    assert r["results"]["user_confirmed"] is False
    assert r["results"]["quantile_overview"] and r["results"]["sensitivity"]
    assert {p["preset"] for p in r["results"]["presets"]} == set(cfg["screen_analysis"]["preset_targets"])
    advice = r["results"]["llm_advice"]
    assert advice["text"] == "测试桩:初筛阈值建议" and advice["note"] == "仅参考建议，不构成决策"
    base = cfg["screen_rules"]
    assert len(advice["suggested_rules"]) == len(base)
    assert all((a["stat"], a["op"], a["level"]) == (b["stat"], b["op"], b["level"])
               for a, b in zip(advice["suggested_rules"], base))
    _confirm("analysis_fst_var_select")

    # 推进至指标终筛(final_var_select)前置分析决策暂停:存活指标统计量 + 桩 LLM 建议,只断言结构性
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    _run_analysis("final_var_select")
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select"
    assert r["results"]["user_confirmed"] is False
    feats = {row["feature"] for row in r["results"]["feature_stats"]}
    assert feats and feats <= FEATURES
    assert r["results"]["cluster_compare"]
    assert {"gain_ratio_quantiles", "top_gain"} <= set(r["results"]["importance_dist"])
    assert r["results"]["llm_advice"] == {"text": "测试桩:终筛删除建议", "suggested_drop": [],
                                          "note": "仅参考建议，不构成决策"}
    _confirm("analysis_final_var_select")

    # 推进至超参挑选(hyperparam_choose)决策暂停:真实寻参 6 trial,纯确定性排序;终筛已执行
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "hyperparam_choose"
    selected = _read_env("final_var_select")["results"]["selected"]
    assert selected and set(selected) <= feats
    assert r["results"]["chosen_params"] and isinstance(r["results"]["trial_id"], int)
    # SHAP贡献分析(shap_contrib_analysis):6 trials 全分析(shap_top_n 默认 20),llm_advice 由 Agent 写回固定标注
    shap = _read_env("shap_contrib_analysis")
    assert len(shap["results"]["trials"]) == 6
    assert shap["results"]["llm_advice"]["note"] == "仅参考建议，不构成决策"
    assert shap["summary"]["n_trials_analyzed"] == 6
    for c in r["results"]["candidates"]:  # candidates 含 SHAP 漂移摘要 3 列(纯抽取)
        assert {"shap_max_drift_ratio", "shap_max_drift_feature", "shap_mean_share_delta"} <= set(c)
    _confirm("hyperparam_choose")

    # 推进至全流程完成
    r = _drive()
    assert r["state"] == "done"

    # 断言 1:artifact 全生成(19 步减规则初筛 fst_var_select 无自身信封 = 18,另加清洗/初筛/终筛前置分析文件 = 21)
    files = sorted(Path("runs", RUN, "artifacts").glob(f"{RUN}_*.json"))
    assert len(files) == 21
    assert {f.stem.removeprefix(f"{RUN}_") for f in files} == (
        {s["step"] for s in WORKFLOW} - {"fst_var_select"}
        | {"analysis_pre_join_clean", "analysis_fst_var_select", "analysis_final_var_select"})

    # 断言 2:信封 schema 合法(协议 5.2 字段齐全,run_id/step 与文件名一致,全 success;分析文件名带 analysis_ 前缀,step 仍为步骤英文名)
    for f in files:
        env = json.loads(f.read_text(encoding="utf-8"))
        assert ENVELOPE_KEYS <= set(env)
        assert env["run_id"] == RUN and env["status"] == "success"
        assert env["step"] == f.stem.removeprefix(f"{RUN}_").removeprefix("analysis_")

    # 断言 3:上下游特征数单调不增(真实统计,不断言具体数值)
    n_join = _read_env("data_join")["results"]["n_features"]
    # 部分键连接明细:X1 双键为基,X2 按 test_id 单键接入
    jd = _read_env("data_join")["results"]["join_details"]
    assert jd[0]["file_key"] == "synth_X1" and jd[0]["keys"] == ["TEST_ID_COL", "DS_COL"]
    assert jd[1]["file_key"] == "synth_X2" and jd[1]["keys"] == ["TEST_ID_COL"]
    waterfall = _read_env("stat_wide_merge")["results"]["waterfall"]
    n_screen = waterfall[-1]["remaining_count"]
    n_select = len(_read_env("final_var_select")["results"]["selected"])
    assert n_join == 12
    assert n_join >= n_screen >= n_select >= 1

    # 断言 4:清洗/宽表 csv、模型文件与报告产物
    assert (Path("runs") / RUN /"data" / f"{RUN}_joined.csv").exists()
    assert (Path("runs") / RUN /"data" / f"{RUN}_stat_wide.csv").exists()
    assert (Path("runs") / RUN /"models" / f"{RUN}_model.txt").exists()
    assert _read_env("model_train_eval")["results"]["bin_tables"]
    fr = _read_env("final_report")["results"]
    assert fr["xlsx_path"] == f"runs/{RUN}/reports/{RUN}_final_report.xlsx"
    assert (Path("runs") / RUN /"reports" / f"{RUN}_final_report.xlsx").exists()
    assert fr["sheets"] == ["口径", "参数与特征", "模型效果", "模型稳定性", "分箱排序", "分布统计", "入模变量信息"]

    # 断言 5:全程无失败信封
    assert not list(Path("runs").glob("*/errors/*.json"))