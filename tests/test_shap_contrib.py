# -*- coding: utf-8 -*-
# tests/test_shap_contrib.py — L1 金样本:SHAP贡献分析(shap_contrib_analysis)真实实现 tools/shap_contrib.py
# 金样本(AGENTS.md 8.1):SHAP 可加性 Σcontrib+bias==raw margin(1e-6);share/share_delta 手算对照;
# 重训口径与 bayes_search 完全一致(独立重训参照);退化边界:oot 空/单类、Σmean_abs_shap=0
import copy
import json
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.model_selection import train_test_split

from conftest import ROOT, RUN
from shap_contrib import cross_trial_table, drift_table, shap_contrib
from common.artifact import BusinessError

FEATS = ["f_signal", "f_noise"]
SPACE = {"num_leaves": [2, 8, "int"], "learning_rate": [0.05, 0.2, "log"],
         "random_state": [0, 2147483647, "int"]}
SORT_RULES = [{"metric": "oot_ks", "weight": 1.0}]
CFG = {
    "data": {"target_col": "target", "model_split": {"test_size": 0.3}},
    "binning": {"psi_bins": 5, "eval_bins": 5},
    "score": {"expn": 150, "intv": 300, "eps": 1e-6},
    "shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2},
    "search": {"n_trials": 6, "objective": "0.5*test_auc + 0.5*test_ks", "auc_gap_max": 0.05,
               "TPE_seed": 42, "num_boost_round": 30, "early_stopping_rounds": 5,
               "lift_points": [0.01, 0.05, 0.1, 0.9, 0.95, 0.99], "search_space": SPACE},
    "params_sort_rules": SORT_RULES,
    "shap_top_n": 2,
}


def _cfg(**overrides):
    c = copy.deepcopy(CFG)
    c.update(overrides)
    return c


def _golden_wide():
    """260 行:200 base + 60 oot;f_signal 中等强度信号、f_noise 随机(同 test_bayes_search 金样本)"""
    rng = np.random.default_rng(42)
    n = 260
    y = np.tile([0, 1], n // 2)
    return pd.DataFrame({
        "f_signal": y * 10 + rng.normal(scale=1.5, size=n),
        "f_noise": rng.normal(size=n),
        "target": y.astype(float),
        "split": ["base_data"] * 200 + ["test_data"] * 60,
    })


def _trials():
    """3 行扁平 trials(手工构造):oot_ks 排序应为 trial 2 > 3 > 1;shap_top_n=2 → 分析 2、3"""
    return [
        {"trial_id": 1, "num_leaves": 4, "learning_rate": 0.10, "random_state": 42,
         "oot_ks": 0.30, "overfit": False},
        {"trial_id": 2, "num_leaves": 6, "learning_rate": 0.08, "random_state": 7,
         "oot_ks": 0.40, "overfit": False},
        {"trial_id": 3, "num_leaves": 3, "learning_rate": 0.15, "random_state": 123,
         "oot_ks": 0.35, "overfit": False},
    ]


def _setup(sandbox, envelope, wide, trials=None):
    """预置宽表连接(data_join)csv+信封、贝叶斯寻参(bayes_search)信封"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    joined = f"runs/{RUN}/data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    envelope("bayes_search", {"features": FEATS, "trials": _trials() if trials is None else trials})
    return pd.read_csv(sandbox / joined)


def _ref_contrib(wide, row):
    """独立重训参照(口径同 bayes_search):同 random_state 划分、别名映射、test 早停,
    返回 test/oot 两群体 pred_contrib 矩阵"""
    is_base = (wide["split"] == "base_data").to_numpy()
    X_base = wide.loc[is_base, FEATS]
    y_base = wide.loc[is_base, "target"].to_numpy(dtype=float)
    idx_tr, idx_te = train_test_split(np.arange(len(y_base)), test_size=0.3, random_state=row["random_state"])
    params = {"num_leaves": row["num_leaves"], "learning_rate": row["learning_rate"],
              "seed": row["random_state"], "objective": "binary", "metric": "auc",
              "verbosity": -1, "num_threads": 1, "n_jobs": 1, "deterministic": True}
    dtrain = lgb.Dataset(X_base.iloc[idx_tr], label=y_base[idx_tr])
    dtest = lgb.Dataset(X_base.iloc[idx_te], label=y_base[idx_te], reference=dtrain)
    booster = lgb.train(params, dtrain, num_boost_round=30, valid_sets=[dtest],
                        callbacks=[lgb.early_stopping(5, verbose=False)])
    is_oot = (wide["split"] == "test_data").to_numpy()
    ct = booster.predict(X_base.iloc[idx_te], num_iteration=booster.best_iteration, pred_contrib=True)
    co = booster.predict(wide.loc[is_oot, FEATS], num_iteration=booster.best_iteration, pred_contrib=True)
    return ct, co


#============== 纯函数金样本 ===============

def test_drift_golden_handcalc():
    """手算金样本:ct mean_abs=[2,0]→share=[1,0],co mean_abs=[0,1]→share=[0,1],
    share_delta=[1,1];max=1 并列取 features 首个;mean_share_delta=1;bias 列不入统计"""
    ct = np.array([[2.0, 0.0, 0.5], [2.0, 0.0, 0.5]])
    co = np.array([[0.0, 1.0, -0.2], [0.0, 1.0, -0.2]])
    rows, mx, mxf, mean_d = drift_table(ct, co, ["a", "b"])
    assert rows[0] == {"feature": "a", "mean_shap_test": 2.0, "mean_shap_oot": 0.0,
                       "mean_abs_shap_test": 2.0, "mean_abs_shap_oot": 0.0,
                       "share_test": 1.0, "share_oot": 0.0, "share_delta": 1.0}
    assert rows[1]["share_test"] == 0.0 and rows[1]["share_oot"] == 1.0
    assert rows[1]["mean_shap_test"] == 0.0 and rows[1]["mean_shap_oot"] == 1.0
    assert (mx, mxf, mean_d) == (1.0, "a", 1.0)


def test_drift_signed_mean():
    """带符号均值保留方向:负贡献均值不被绝对值吞掉"""
    ct = np.array([[-3.0, 1.0, 0.0], [-1.0, 1.0, 0.0]])
    co = np.array([[1.0, 1.0, 0.0], [1.0, 1.0, 0.0]])
    rows, _, _, _ = drift_table(ct, co, ["a", "b"])
    assert rows[0]["mean_shap_test"] == -2.0
    assert rows[0]["mean_abs_shap_test"] == 2.0


def test_drift_zero_degenerate():
    """Σmean_abs_shap=0(任一群体)→ share/share_delta 与摘要 3 列 null"""
    ct = np.zeros((3, 3))
    co = np.array([[1.0, 0.0, 0.0]] * 3)
    rows, mx, mxf, mean_d = drift_table(ct, co, ["a", "b"])
    for r in rows:
        assert r["share_test"] is None and r["share_oot"] is None and r["share_delta"] is None
    assert (mx, mxf, mean_d) == (None, None, None)


def test_cross_trial_sort():
    """cross_trial 按 mean_share_delta 降序、并列按 features 顺序;全退化 → None"""
    rows = [
        {"drift_table": [{"share_delta": 0.1}, {"share_delta": 0.3}]},
        {"drift_table": [{"share_delta": 0.3}, {"share_delta": 0.1}]},
    ]
    cross = cross_trial_table(rows, ["a", "b"])
    assert [r["feature"] for r in cross] == ["a", "b"]  # 均值并列 0.2 → features 顺序
    assert cross[0] == {"feature": "a", "mean_share_delta": pytest.approx(0.2), "max_share_delta": 0.3}
    assert cross_trial_table([{"drift_table": None}], ["a"]) is None


#============== 全流程金样本 ===============

def test_additivity(sandbox, envelope):
    """SHAP 可加性:Σcontrib(含 bias 列)==raw margin(log-odds),test/oot 两群体逐行 1e-6"""
    wide = _setup(sandbox, envelope, _golden_wide())
    is_base = (wide["split"] == "base_data").to_numpy()
    X_base = wide.loc[is_base, FEATS]
    y_base = wide.loc[is_base, "target"].to_numpy(dtype=float)
    from bayes_search import train_trial, _params
    booster, best_it, _, idx_te = train_trial(_trials()[1], X_base, y_base, _params(CFG))
    for X in (X_base.iloc[idx_te], wide.loc[~is_base, FEATS]):
        contrib = booster.predict(X, num_iteration=best_it, pred_contrib=True)
        raw = booster.predict(X, num_iteration=best_it, raw_score=True)
        assert np.allclose(contrib.sum(axis=1), raw, atol=1e-6)


def test_success_crosscheck(sandbox, envelope):
    """成功通路:TOP shap_top_n=2 按 oot_ks 取 trial 2、3;独立重训参照手算 mean_abs/share/share_delta
    1e-6 对照;摘要 3 列/cross_trial/summary 与漂移表一致;llm_advice 工具侧 null 占位"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, summary = shap_contrib(CFG, RUN)
    assert set(results) == {"shap_top_n", "sort_rules", "trials", "cross_trial", "llm_advice"}
    assert results["shap_top_n"] == 2 and results["sort_rules"] == SORT_RULES
    assert results["llm_advice"] is None and "warning" not in results
    assert [t["trial_id"] for t in results["trials"]] == [2, 3]
    ref = {}
    for t in results["trials"]:
        row = next(r for r in _trials() if r["trial_id"] == t["trial_id"])
        ct, co = _ref_contrib(wide, row)
        abs_t, abs_o = np.abs(ct[:, :2]).mean(axis=0), np.abs(co[:, :2]).mean(axis=0)
        share_t, share_o = abs_t / abs_t.sum(), abs_o / abs_o.sum()
        deltas = np.abs(share_o - share_t)
        ref[t["trial_id"]] = deltas
        assert [r["feature"] for r in t["drift_table"]] == FEATS
        for j, r in enumerate(t["drift_table"]):
            assert r["mean_abs_shap_test"] == pytest.approx(abs_t[j], abs=1e-6)
            assert r["mean_abs_shap_oot"] == pytest.approx(abs_o[j], abs=1e-6)
            assert r["share_test"] == pytest.approx(share_t[j], abs=1e-6)
            assert r["share_oot"] == pytest.approx(share_o[j], abs=1e-6)
            assert r["share_delta"] == pytest.approx(deltas[j], abs=1e-6)
        jmax = int(np.argmax(deltas))
        assert t["shap_max_drift_ratio"] == pytest.approx(deltas[jmax], abs=1e-6)
        assert t["shap_max_drift_feature"] == FEATS[jmax]
        assert t["shap_mean_share_delta"] == pytest.approx(deltas.mean(), abs=1e-6)
    cross = results["cross_trial"]
    means = {f: np.mean([ref[tid][j] for tid in (2, 3)]) for j, f in enumerate(FEATS)}
    assert [r["feature"] for r in cross] == sorted(FEATS, key=lambda f: -means[f])
    for r in cross:
        j = FEATS.index(r["feature"])
        assert r["mean_share_delta"] == pytest.approx(means[r["feature"]], abs=1e-6)
        assert r["max_share_delta"] == pytest.approx(max(ref[tid][j] for tid in (2, 3)), abs=1e-6)
    assert summary == {"n_trials_analyzed": 2, "top_drift_feature": cross[0]["feature"],
                       "max_share_delta": cross[0]["max_share_delta"]}


def _assert_oot_null(results, summary):
    for t in results["trials"]:
        assert t["drift_table"] is None
        assert t["shap_max_drift_ratio"] is None and t["shap_max_drift_feature"] is None
        assert t["shap_mean_share_delta"] is None
    assert results["cross_trial"] is None and results["llm_advice"] is None
    assert "warning" in results
    assert summary["top_drift_feature"] is None and summary["max_share_delta"] is None


def test_oot_empty(sandbox, envelope):
    """oot 空集 → 漂移字段/cross_trial/llm_advice null+warning,正常返回"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide)
    results, summary = shap_contrib(CFG, RUN)
    _assert_oot_null(results, summary)
    assert summary["n_trials_analyzed"] == 2


def test_oot_single_class(sandbox, envelope):
    """oot 标签单一类别 → null+warning"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "test_data", "target"] = 1.0
    _setup(sandbox, envelope, wide)
    results, summary = shap_contrib(CFG, RUN)
    _assert_oot_null(results, summary)


def test_metric_null(sandbox, envelope):
    """排序 metric 值为 null → business_error(口径同超参挑选)"""
    trials = _trials()
    trials[0]["oot_ks"] = None
    _setup(sandbox, envelope, _golden_wide(), trials=trials)
    with pytest.raises(BusinessError) as ei:
        shap_contrib(CFG, RUN)
    assert ei.value.code == "business_error"


def test_reproducible(sandbox, envelope):
    """L3:同配置重跑两次 results/summary 逐位一致"""
    _setup(sandbox, envelope, _golden_wide())
    r1, s1 = shap_contrib(CFG, RUN)
    r2, s2 = shap_contrib(CFG, RUN)
    assert r1 == r2 and s1 == s2


@pytest.mark.parametrize("mutate", [
    lambda c: c.pop("shap_top_n"),
    lambda c: c.pop("params_sort_rules"),
])
def test_missing_params(sandbox, mutate):
    """必填键缺失 → missing_param"""
    c = _cfg()
    mutate(c)
    with pytest.raises(BusinessError) as ei:
        shap_contrib(c, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("overrides", [
    {"shap_top_n": 0}, {"shap_top_n": 1.5}, {"params_sort_rules": []},
])
def test_invalid_params(sandbox, overrides):
    """shap_top_n 须正整数、params_sort_rules 须非空列表 → invalid_param"""
    with pytest.raises(BusinessError) as ei:
        shap_contrib(_cfg(**overrides), RUN)
    assert ei.value.code == "invalid_param"


def test_upstream_missing(sandbox):
    """bayes_search 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="bayes_search"):
        shap_contrib(CFG, RUN)


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "shap_contrib.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=120)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params(6 键)/summary 合法"""
    _setup(sandbox, envelope, _golden_wide())
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_shap_contrib_analysis.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "shap_contrib_analysis" and env["tool"] == "tools/shap_contrib.py"
    assert env["params"] == {
        "shap_top_n": 2, "params_sort_rules": SORT_RULES, "search.search_space": SPACE,
        "search.num_boost_round": 30, "search.early_stopping_rounds": 5,
        "data.model_split": {"test_size": 0.3}}
    assert env["summary"]["n_trials_analyzed"] == 2


def test_cli_business_error(sandbox, envelope, cfg):
    """CLI 排序 metric null:exit 2,失败信封落 errors/,code=business_error"""
    trials = _trials()
    trials[0]["oot_ks"] = None
    _setup(sandbox, envelope, _golden_wide(), trials=trials)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_shap_contrib_analysis.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}