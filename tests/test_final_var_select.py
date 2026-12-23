# -*- coding: utf-8 -*-
# tests/test_final_var_select.py — L1 金样本:指标终筛(final_var_select)真实实现 tools/final_var_select.py
# 金样本为手工构造合成完整统计宽表(AGENTS.md 8.2):簇内代表/去重/低重要度剔除逐条手算
# 裁决(2026-12-04):selected==0 正常落库空清单交决策点;缺 kept/补齐列 → invalid_data
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from conftest import ROOT, RUN
from final_var_select import final_var_select
from common.artifact import BusinessError, InvalidDataError

RULES = [{"stat": "gain_ratio", "op": ">=", "value": 0.001, "level": "exclude"}]
CFG = {"screen_rules": RULES, "screen_options": {"drop_low_importance": False},
       "corr": {"cluster_representative": "iv"}}
STAT_PATH = f"runs/{RUN}/data/{RUN}_stat_wide.csv"

# 金样本:簇1 f1(iv .5)/f2(iv .3)→留 f1;簇2 f3(iv .2,gain 40)/f9(iv .3,gain 10)→iv 留 f9、importance 留 f3;
# 簇3 f5(iv .2,gain_ratio 0)/f6(iv .1)→留 f5,drop_low 时 f5 再被低重要度剔除;f4 初筛剔除
GOLDEN = pd.DataFrame({
    "file_name": ["fx"] * 7,
    "feature": ["f1", "f2", "f3", "f9", "f4", "f5", "f6"],
    "iv_total": [0.5, 0.3, 0.2, 0.3, 0.01, 0.2, 0.1],
    "kept": [True, True, True, True, False, True, True],
    "reason": ["", "", "", "", "exclude:iv_total >= 0.02 不满足(iv_total=0.01)", "", ""],
    "cluster_id": [1.0, 1.0, 2.0, 2.0, np.nan, 3.0, 3.0],
    "gain": [100.0, 60.0, 40.0, 10.0, np.nan, 0.0, 0.0],
    "gain_ratio": [0.5, 0.3, 0.2, 0.1, np.nan, 0.0, 0.0],
    "rank": [1.0, 2.0, 3.0, 6.0, np.nan, 4.0, 5.0],
})


def _setup(sandbox, envelope, wide=None):
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    (GOLDEN if wide is None else wide).to_csv(sandbox / STAT_PATH, index=False)
    envelope("stat_wide_merge", {"wide_path": STAT_PATH})


def _cfg(rep="iv", drop_low=False):
    return {"screen_rules": RULES, "screen_options": {"drop_low_importance": drop_low},
            "corr": {"cluster_representative": rep}}


def test_golden_iv_mode(sandbox, envelope):
    """金样本 iv 模式:簇内留 IV 最高;初筛剔除沿用 reason;user_confirmed=False 交决策点"""
    _setup(sandbox, envelope)
    results, summary = final_var_select(CFG, RUN)
    assert results["selected"] == ["f1", "f9", "f5"]
    assert results["user_confirmed"] is False
    d = {r["feature"]: r["reason"] for r in results["dropped"]}
    assert set(d) == {"f2", "f3", "f4", "f6"}
    assert d["f4"] == "exclude:iv_total >= 0.02 不满足(iv_total=0.01)"
    assert "簇内去重" in d["f2"] and "f1" in d["f2"]
    assert "簇内去重" in d["f3"] and "f9" in d["f3"]
    assert summary == {"selected": 3, "dropped": 4}


def test_importance_mode(sandbox, envelope):
    """importance 模式:簇2 留 gain 最高的 f3(而非 iv 最高的 f9)"""
    _setup(sandbox, envelope)
    results, _ = final_var_select(_cfg(rep="importance"), RUN)
    assert results["selected"] == ["f1", "f3", "f5"]
    d = {r["feature"]: r["reason"] for r in results["dropped"]}
    assert "f3" in d["f9"]


def test_tie_stable_first(sandbox, envelope):
    """rep_stat 并列:稳定排序保留首现 f7"""
    wide = pd.DataFrame({
        "feature": ["f7", "f8"], "iv_total": [0.15, 0.15], "kept": [True, True], "reason": ["", ""],
        "cluster_id": [4.0, 4.0], "gain": [5.0, 5.0], "gain_ratio": [0.5, 0.5], "rank": [1.0, 2.0],
    })
    _setup(sandbox, envelope, wide=wide)
    results, _ = final_var_select(CFG, RUN)
    assert results["selected"] == ["f7"]
    assert results["dropped"][0]["feature"] == "f8"


def test_drop_low_importance(sandbox, envelope):
    """drop_low_importance=true:f5 gain_ratio=0 不满足 >=0.001 → 低重要度剔除"""
    _setup(sandbox, envelope)
    results, summary = final_var_select(_cfg(drop_low=True), RUN)
    assert results["selected"] == ["f1", "f9"]
    d = {r["feature"]: r["reason"] for r in results["dropped"]}
    assert "低重要度剔除" in d["f5"]
    assert summary == {"selected": 2, "dropped": 5}


def test_drop_low_null_skip(sandbox, envelope):
    """gain_ratio=null 跳过判定:f5 保留"""
    wide = GOLDEN.copy()
    wide.loc[wide["feature"] == "f5", "gain_ratio"] = np.nan
    _setup(sandbox, envelope, wide=wide)
    results, _ = final_var_select(_cfg(drop_low=True), RUN)
    assert "f5" in results["selected"]


def test_empty_selected_normal(sandbox, envelope):
    """裁决(2026-12-04):全部初筛剔除 → selected 空清单正常落库,交决策点裁决"""
    wide = GOLDEN.copy()
    wide["kept"] = False
    wide["reason"] = "初筛剔除"
    _setup(sandbox, envelope, wide=wide)
    results, summary = final_var_select(CFG, RUN)
    assert results["selected"] == [] and results["user_confirmed"] is False
    assert summary == {"selected": 0, "dropped": 7}


def test_kept_column_missing(sandbox, envelope):
    """缺 kept 列(初筛未跑)→ invalid_data"""
    _setup(sandbox, envelope, wide=GOLDEN.drop(columns=["kept", "reason"]))
    with pytest.raises(InvalidDataError, match="kept"):
        final_var_select(CFG, RUN)


def test_complete_columns_missing(sandbox, envelope):
    """缺补齐列(补齐未跑)→ invalid_data,提示先跑 stat_wide_complete"""
    _setup(sandbox, envelope, wide=GOLDEN.drop(columns=["cluster_id", "gain"]))
    with pytest.raises(InvalidDataError, match="补齐"):
        final_var_select(CFG, RUN)


def test_missing_screen_rules(sandbox, envelope):
    """screen_rules 缺失 → missing_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        final_var_select({"screen_options": {"drop_low_importance": False}}, RUN)
    assert ei.value.code == "missing_param"


def test_invalid_rule(sandbox, envelope):
    """screen_rules 非法 op → invalid_param"""
    _setup(sandbox, envelope)
    cfg = dict(CFG, screen_rules=[{"stat": "gain_ratio", "op": "!=", "value": 0.001, "level": "exclude"}])
    with pytest.raises(BusinessError) as ei:
        final_var_select(cfg, RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("cfg_patch", [
    {"corr": {"cluster_representative": "gain"}},
    {"screen_options": {"drop_low_importance": "true"}},
])
def test_invalid_options(sandbox, envelope, cfg_patch):
    """cluster_representative 非枚举 / drop_low_importance 非 bool → invalid_param"""
    _setup(sandbox, envelope)
    cfg = dict(CFG, **cfg_patch)
    with pytest.raises(BusinessError) as ei:
        final_var_select(cfg, RUN)
    assert ei.value.code == "invalid_param"


def test_upstream_missing(sandbox, envelope):
    """stat_wide_merge 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="stat_wide_merge"):
        final_var_select(CFG, RUN)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入连续执行两次,results/summary 逐位一致"""
    _setup(sandbox, envelope)
    r1, s1 = final_var_select(CFG, RUN)
    r2, s2 = final_var_select(CFG, RUN)
    assert r1 == r2 and s1 == s2


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "final_var_select.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params/summary 合法"""
    _setup(sandbox, envelope)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_final_var_select.json"
    assert s["summary"] == {"selected": 3, "dropped": 4}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "final_var_select" and env["tool"] == "tools/final_var_select.py"
    assert env["params"] == {"screen_rules": RULES, "screen_options": {"drop_low_importance": False},
                             "corr.cluster_representative": "iv"}
    assert env["results"]["user_confirmed"] is False


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI 缺补齐列:exit 4,失败信封落 errors/,code=invalid_data"""
    _setup(sandbox, envelope, wide=GOLDEN.drop(columns=["cluster_id"]))
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_final_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


#============== 用户手工剔除(manual_drop,前置分析确认卡写回 config) ===============

def test_manual_drop(sandbox, envelope):
    """manual_drop=["f9"]:f9 移出 selected,reason=用户手工剔除"""
    _setup(sandbox, envelope)
    cfg = dict(CFG, screen_options={"drop_low_importance": False, "manual_drop": ["f9"]})
    results, summary = final_var_select(cfg, RUN)
    assert results["selected"] == ["f1", "f5"]
    d = {r["feature"]: r["reason"] for r in results["dropped"]}
    assert d["f9"] == "用户手工剔除"
    assert summary == {"selected": 2, "dropped": 5}


def test_manual_drop_already_dropped_noop(sandbox, envelope):
    """manual_drop 指向已被簇内去重剔除的 f2:不重复落 dropped,清单不变"""
    _setup(sandbox, envelope)
    cfg = dict(CFG, screen_options={"drop_low_importance": False, "manual_drop": ["f2"]})
    results, _ = final_var_select(cfg, RUN)
    base, _ = final_var_select(CFG, RUN)
    assert results == base


def test_manual_drop_invalid(sandbox, envelope):
    """manual_drop 非字符串列表 → invalid_param"""
    _setup(sandbox, envelope)
    cfg = dict(CFG, screen_options={"drop_low_importance": False, "manual_drop": "f1"})
    with pytest.raises(BusinessError) as ei:
        final_var_select(cfg, RUN)
    assert ei.value.code == "invalid_param"


#============== 终筛前置分析(--analyze) ===============

FINAL_COLS = ["feature", "cluster_id", "iv_total", "gain", "gain_ratio", "rank"]
ACFG = dict(CFG, screen_analysis={"final_cols": FINAL_COLS, "quantiles": [0.25, 0.5, 0.75], "gain_top_n": 3})


# 簇代表对比金样本:逐簇成员 iv/gain/gain_ratio + 双代表标记
# c1 双代表 f1;c2 iv 代表 f9(iv 0.3>0.2)、importance 代表 f3(gain 40>10);c3 双代表 f5(gain 并列 0 取首现)
GOLDEN_CLUSTER = [
    {"cluster_id": 1.0, "feature": "f1", "iv_total": 0.5, "gain": 100.0, "gain_ratio": 0.5,
     "is_iv_rep": True, "is_imp_rep": True},
    {"cluster_id": 1.0, "feature": "f2", "iv_total": 0.3, "gain": 60.0, "gain_ratio": 0.3,
     "is_iv_rep": False, "is_imp_rep": False},
    {"cluster_id": 2.0, "feature": "f3", "iv_total": 0.2, "gain": 40.0, "gain_ratio": 0.2,
     "is_iv_rep": False, "is_imp_rep": True},
    {"cluster_id": 2.0, "feature": "f9", "iv_total": 0.3, "gain": 10.0, "gain_ratio": 0.1,
     "is_iv_rep": True, "is_imp_rep": False},
    {"cluster_id": 3.0, "feature": "f5", "iv_total": 0.2, "gain": 0.0, "gain_ratio": 0.0,
     "is_iv_rep": True, "is_imp_rep": True},
    {"cluster_id": 3.0, "feature": "f6", "iv_total": 0.1, "gain": 0.0, "gain_ratio": 0.0,
     "is_iv_rep": False, "is_imp_rep": False},
]
# 重要度分布金样本:gain_ratio 升序 [0,0,0.1,0.2,0.3,0.5],线性插值分位 0.025/0.15/0.275;
# top3 gain 100/60/40,总 gain 210,累计占比 100/210、160/210、200/210(round6)
GOLDEN_DIST = {
    "gain_ratio_quantiles": [{"quantile": 0.25, "value": 0.025},
                             {"quantile": 0.5, "value": 0.15},
                             {"quantile": 0.75, "value": 0.275}],
    "top_gain": [{"rank": 1, "feature": "f1", "gain": 100.0, "gain_ratio": 0.5, "cum_gain_share": 0.47619},
                 {"rank": 2, "feature": "f2", "gain": 60.0, "gain_ratio": 0.3, "cum_gain_share": 0.761905},
                 {"rank": 3, "feature": "f3", "gain": 40.0, "gain_ratio": 0.2, "cum_gain_share": 0.952381}],
}


def test_analyze_golden(sandbox, envelope):
    """金样本前置分析:feature_stats/簇代表对比/重要度分布逐格手算一致;llm_advice=null;不执行筛选"""
    _setup(sandbox, envelope)
    from final_var_select import final_analysis
    results, summary = final_analysis(ACFG, RUN)
    assert [r["feature"] for r in results["feature_stats"]] == ["f1", "f2", "f3", "f9", "f5", "f6"]
    assert results["cluster_compare"] == GOLDEN_CLUSTER
    assert results["importance_dist"] == GOLDEN_DIST
    assert results["feature_stats"][0] == {"feature": "f1", "cluster_id": 1.0, "iv_total": 0.5,
                                           "gain": 100.0, "gain_ratio": 0.5, "rank": 1.0}
    assert results["llm_advice"] is None and results["user_confirmed"] is False
    assert summary == {"n_features": 6, "n_cols": 6}
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_analysis_final_var_select.json").read_text(encoding="utf-8"))
    assert env["step"] == "final_var_select" and env["status"] == "success"
    assert env["params"] == {"mode": "analyze", "screen_analysis.final_cols": FINAL_COLS}
    # 不执行筛选:宽表 kept/reason 不变,不产本步默认信封
    wide = pd.read_csv(sandbox / STAT_PATH)
    assert wide["kept"].tolist() == GOLDEN["kept"].tolist()
    assert not (sandbox / "runs" / RUN / "artifacts" / f"{RUN}_final_var_select.json").exists()


def test_analyze_null_to_none(sandbox, envelope):
    """存活指标统计量 NaN → 信封 null(JSON 合法)"""
    wide = GOLDEN.copy()
    wide.loc[wide["feature"] == "f5", "gain_ratio"] = np.nan
    _setup(sandbox, envelope, wide=wide)
    from final_var_select import final_analysis
    results, _ = final_analysis(ACFG, RUN)
    row = next(r for r in results["feature_stats"] if r["feature"] == "f5")
    assert row["gain_ratio"] is None


def test_analyze_missing_final_cols(sandbox, envelope):
    """config 缺 screen_analysis.final_cols → missing_param"""
    _setup(sandbox, envelope)
    from final_var_select import final_analysis
    with pytest.raises(BusinessError) as ei:
        final_analysis(CFG, RUN)
    assert ei.value.code == "missing_param"


def test_analyze_invalid_final_cols(sandbox, envelope):
    """final_cols 非列表 → invalid_param"""
    _setup(sandbox, envelope)
    from final_var_select import final_analysis
    cfg = dict(CFG, screen_analysis={"final_cols": "feature"})
    with pytest.raises(BusinessError) as ei:
        final_analysis(cfg, RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("sa_patch", [
    {"quantiles": []}, {"quantiles": [0.5, 0.25]}, {"quantiles": [0, 0.5]},
    {"gain_top_n": 0}, {"gain_top_n": True}, {"gain_top_n": 2.5},
])
def test_analyze_invalid_dist_config(sandbox, envelope, sa_patch):
    """重要度分布配置非法:quantiles 空/非升序/越界、gain_top_n 非正整数 → invalid_param"""
    _setup(sandbox, envelope)
    from final_var_select import final_analysis
    cfg = dict(ACFG, screen_analysis=dict(ACFG["screen_analysis"], **sa_patch))
    with pytest.raises(BusinessError) as ei:
        final_analysis(cfg, RUN)
    assert ei.value.code == "invalid_param"


def test_analyze_column_missing(sandbox, envelope):
    """final_cols 含宽表不存在列 → invalid_data"""
    _setup(sandbox, envelope)
    from final_var_select import final_analysis
    cfg = dict(CFG, screen_analysis={"final_cols": ["feature", "no_such_col"], "quantiles": [0.5]})
    with pytest.raises(InvalidDataError, match="no_such_col"):
        final_analysis(cfg, RUN)


def test_analyze_complete_columns_missing(sandbox, envelope):
    """缺补齐列(补齐未跑)→ invalid_data"""
    _setup(sandbox, envelope, wide=GOLDEN.drop(columns=["cluster_id"]))
    from final_var_select import final_analysis
    with pytest.raises(InvalidDataError, match="补齐"):
        final_analysis(ACFG, RUN)


def _cli_analyze(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "final_var_select.py"), "--config", cfg_path,
         "--run-id", RUN, "--analyze"],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_cli_analyze_success(sandbox, envelope, cfg):
    """CLI --analyze:exit 0,状态行 out 指向分析文件,不产本步默认信封"""
    _setup(sandbox, envelope)
    r = _cli_analyze(cfg(**ACFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_analysis_final_var_select.json"
    assert s["summary"] == {"n_features": 6, "n_cols": 6}
    assert not (sandbox / "runs" / RUN / "artifacts" / f"{RUN}_final_var_select.json").exists()


def test_cli_analyze_missing_param(sandbox, envelope, cfg):
    """CLI --analyze 缺 final_cols:exit 2,失败信封落 errors/ 分析信封名(与 server 路由同源),code=missing_param"""
    _setup(sandbox, envelope)
    r = _cli_analyze(cfg(**CFG), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_analysis_final_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "final_var_select" and env["error"]["code"] == "missing_param"
    assert not (sandbox / "runs" / RUN / "errors" / f"{RUN}_final_var_select.json").exists()


def test_cli_analyze_invalid_data(sandbox, envelope, cfg):
    """CLI --analyze 缺补齐列:exit 4,失败信封落 errors/ 分析信封名"""
    _setup(sandbox, envelope, wide=GOLDEN.drop(columns=["cluster_id"]))
    r = _cli_analyze(cfg(**ACFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_analysis_final_var_select.json"


#============== MOCK 镜像与分析 Agent mock 通路 ===============

def test_mock_analyze_golden(sandbox, envelope):
    """MOCK 前置分析:抽列口径与真实一致;llm_advice 确定性占位(建议剔除宽表末位存活指标 f6)"""
    _setup(sandbox, envelope)
    from mocks.final_var_select import final_analysis as mock_analysis
    results, summary = mock_analysis(ACFG, RUN)
    assert [r["feature"] for r in results["feature_stats"]] == ["f1", "f2", "f3", "f9", "f5", "f6"]
    assert results["cluster_compare"] == GOLDEN_CLUSTER
    assert results["importance_dist"] == GOLDEN_DIST
    assert results["llm_advice"]["suggested_drop"] == ["f6"]
    assert results["llm_advice"]["note"] == "仅参考建议，不构成决策"
    assert results["user_confirmed"] is False
    assert summary == {"n_features": 6, "n_cols": 6}
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_analysis_final_var_select.json").read_text(encoding="utf-8"))
    assert env["tool"] == "tools/mocks/final_var_select.py"


def test_mock_manual_drop(sandbox, envelope):
    """MOCK 终筛 manual_drop:f9 移出 selected,reason=用户手工剔除"""
    _setup(sandbox, envelope)
    from mocks.final_var_select import final_var_select as mock_select
    cfg = dict(CFG, screen_options={"drop_low_importance": False, "manual_drop": ["f9"]})
    results, _ = mock_select(cfg, RUN)
    assert results["selected"] == ["f1", "f5"]
    d = {r["feature"]: r["reason"] for r in results["dropped"]}
    assert d["f9"] == "用户手工剔除"


def test_agent_final_pre_analysis_mock(sandbox, envelope, cfg):
    """分析 Agent step=final_var_select mock 通路:run_tool 路由 mock,不调 LLM,状态行 out 指向分析文件"""
    _setup(sandbox, envelope)
    cfg(mock_mode=True, **ACFG)
    from agents.analysis_agent import AnalysisAgent
    line = AnalysisAgent().call(json.dumps({"step": "final_var_select", "run_id": RUN}))
    r = json.loads(line)
    assert r["status"] == "success" and r["exit_code"] == 0
    assert r["out"] == f"runs/{RUN}/artifacts/{RUN}_analysis_final_var_select.json"
    env = json.loads((sandbox / r["out"]).read_text(encoding="utf-8"))
    assert env["results"]["llm_advice"]["suggested_drop"] == ["f6"]
    assert env["results"]["user_confirmed"] is False


def test_agent_llm_retry_exhausted_envelope_name(sandbox, envelope, cfg, monkeypatch):
    """LLM 建议重试耗尽:失败信封落 errors/ 分析信封名(与 server 路由同源),step 保持本名"""
    _setup(sandbox, envelope)
    cfg(**ACFG)
    monkeypatch.setattr("agents.llm_client.call_llm", lambda msgs, **kw: "非法输出")
    from agents.analysis_agent import AnalysisAgent
    line = AnalysisAgent().call(json.dumps({"step": "final_var_select", "run_id": RUN}))
    r = json.loads(line)
    assert r["status"] == "error" and r["exit_code"] == 2
    assert r["out"] == f"runs/{RUN}/errors/{RUN}_analysis_final_var_select.json"
    env = json.loads((sandbox / r["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "final_var_select" and env["error"]["code"] == "business_error"
