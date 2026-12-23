# -*- coding: utf-8 -*-
# tests/test_l2_workflow.py — L2 流程集成测试(AGENTS.md 8.1):全链路 Mock 闭环端到端
# 1000 行合成数据(固定 seed,6 个月份,split_col 可切 base_data/test_data),
# 执行 WORKFLOW 全部步骤:断言 artifact 全生成(命名注册表)、信封 schema 合法、特征数单调不增、
# 五决策点(含清洗/初筛/终筛前置分析门控)paused→模拟确认→推进,最终 done。测试只用合成数据(8.2),全落 pytest 临时沙箱
import json
from pathlib import Path

from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import WORKFLOW, advance
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"
ENVELOPE_KEYS = {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"}


def _env_path(step):
    return Path("runs") / RUN / "artifacts" / f"{RUN}_{step}.json"


def _read_env(step):
    return json.loads(_env_path(step).read_text(encoding="utf-8"))


def _confirm(step, **extra_results):
    """模拟用户决策确认:信封 results.user_confirmed 写回 true(决策步恢复同源)"""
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
    """前置分析异步辅助:测试阻塞口径,直调分析 Agent 产分析信封后再推进"""
    line = TOOL_REGISTRY["analysis_agent"]().call(
        json.dumps({"step": step, "run_id": RUN}, ensure_ascii=False))
    assert json.loads(line)["status"] == "success"


def test_l2_mock_end_to_end(sandbox):
    """全链路 Mock 闭环:data_peek 逐文件 → 五决策点确认 → done,18 步骤信封 + 3 分析文件 + 模型文件"""
    # 起 run:default_config 全量复制 + mock_mode 开关 + 合成数据登记
    from tools.mocks.gen_synth_data import generate
    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    cfg["data"]["dict_file"] = paths["dict_file"]
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 数据窥探(data_peek):一次一文件,字典不窥探
    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        status = json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False)))
        assert status["status"] == "success"

    # 执行前调度确认门:未放行不执行决策步,await_dispatch 且信封未生成
    r = advance(RUN, config=CFG, step_params={"column_role_infer": {"data_y": "synth_Y"}})
    assert r["state"] == "await_dispatch" and r["step"] == "column_role_infer" and r["executed"] == []
    assert not _env_path("column_role_infer").exists()

    # 放行后推进至列角色推断(column_role_infer)决策暂停
    r = advance(RUN, config=CFG, step_params={"column_role_infer": {"data_y": "synth_Y"}},
                dispatch_approved=True)
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    assert r["results"]["phase"] == "roles_pending" and r["results"]["user_confirmed"] is False
    assert r["summary"]["features"] == 12
    # 模拟确认:角色卡写回 + run 级 config 登记映射与连接键
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])

    # 推进至拼表前清洗(pre_join_clean)前置分析决策暂停:指标统计 + 预填替换值 + mock 确定性 LLM 建议
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean" and r["analysis_pending"] is True
    _run_analysis("pre_join_clean")  # 分析异步辅助:先产分析信封,再推进取决策暂停
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "pre_join_clean"
    assert r["results"]["user_confirmed"] is False
    assert len(r["results"]["feature_stats"]) == 12
    cv = r["results"]["clean_values"]
    assert {(x["file_key"], x["col"]) for x in cv} == {(x["file_key"], x["col"]) for x in _CLEAN_RULES}
    advice = r["results"]["llm_advice"]
    assert advice["note"] == "仅参考建议，不构成决策" and advice["suggested_clean"] == cv
    # 模拟确认:清洗确认卡写回 + config 登记指标级清洗规则
    _confirm("analysis_pre_join_clean")
    _update_cfg(clean_rules=_CLEAN_RULES)

    # 推进至规则初筛(fst_var_select)前置分析决策暂停:分析 Agent 产分位总览/阈值敏感性/方案对比三表
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["analysis_pending"] is True
    _run_analysis("fst_var_select")  # 分析异步辅助:先产分析信封,再推进取决策暂停
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "fst_var_select"
    assert r["results"]["user_confirmed"] is False
    overview = r["results"]["quantile_overview"]
    assert overview and all({"stat", "count", "null_count"} <= set(row) for row in overview)
    sens = r["results"]["sensitivity"]
    assert sens and all({"stat", "op", "candidates"} <= set(s) for s in sens)
    presets = r["results"]["presets"]
    assert {p["preset"] for p in presets} == set(cfg["screen_analysis"]["preset_targets"])
    assert all({"preset_cn", "target_ratio", "quantile_level", "survivors", "median_iv", "rules"} <= set(p)
               for p in presets)
    advice = r["results"]["llm_advice"]
    assert advice["note"] == "仅参考建议，不构成决策"
    base = cfg["screen_rules"]
    assert len(advice["suggested_rules"]) == len(base)
    assert all((a["stat"], a["op"], a["level"]) == (b["stat"], b["op"], b["level"])
               for a, b in zip(advice["suggested_rules"], base))
    _confirm("analysis_fst_var_select")

    # 推进至指标终筛(final_var_select)前置分析决策暂停:初筛存活 11 指标统计量 + mock 确定性 LLM 建议
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    _run_analysis("final_var_select")
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "final_var_select"
    assert r["results"]["user_confirmed"] is False
    feats = {row["feature"] for row in r["results"]["feature_stats"]}
    assert len(feats) == 11  # 初筛存活 11(簇内去重前)
    assert r["results"]["cluster_compare"]
    assert {"gain_ratio_quantiles", "top_gain"} <= set(r["results"]["importance_dist"])
    advice = r["results"]["llm_advice"]
    assert advice["note"] == "仅参考建议，不构成决策" and set(advice["suggested_drop"]) <= feats
    _confirm("analysis_final_var_select")

    # 推进至超参挑选(hyperparam_choose)决策暂停:终筛已执行,簇内去重后保留 10
    r = _drive()
    assert r["state"] == "paused" and r["step"] == "hyperparam_choose"
    selected = _read_env("final_var_select")["results"]["selected"]
    assert set(selected) == {"f0_01", "f0_02", "f0_04", "noise_01", "noise_02",
                             "noise_03", "noise_04", "score_01", "score_02", "score_03"}
    assert set(selected) <= feats
    assert r["results"]["chosen_params"] and isinstance(r["results"]["trial_id"], int)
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

    # 断言 3:上下游特征数单调不增 12 → 11 → 10
    n_join = _read_env("data_join")["results"]["n_features"]
    waterfall = _read_env("stat_wide_merge")["results"]["waterfall"]
    n_screen = waterfall[-1]["remaining_count"]
    n_select = len(_read_env("final_var_select")["results"]["selected"])
    assert (n_join, n_screen, n_select) == (12, 11, 10)
    assert n_join >= n_screen >= n_select

    # 断言 4:模型文件与评估/报告产物
    assert (Path("runs") / RUN /"models" / f"{RUN}_model.txt").exists()
    assert _read_env("model_train_eval")["results"]["bin_tables"]
    fr = _read_env("final_report")["results"]
    assert fr["xlsx_path"] == f"runs/{RUN}/reports/{RUN}_final_report.xlsx"
    assert fr["sheets"] == ["口径", "参数与特征", "模型效果", "模型稳定性", "分箱排序", "分布统计", "入模变量信息"]
    assert fr["source_artifacts"] == [f"runs/{RUN}/artifacts/{RUN}_model_train_eval.json"]

    # 断言 5:全程无失败信封
    assert not list(Path("runs").glob("*/errors/*.json"))