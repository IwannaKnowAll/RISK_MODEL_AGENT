# -*- coding: utf-8 -*-
# tests/test_bayes_search.py — L1 金样本:贝叶斯寻参(bayes_search)真实实现 tools/bayes_search.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2):trial0 同 random_state 独立重训,预测经手写公式转 int score
# 后对照 KS/AUC/LIFT/PSI(1e-6);KS/AUC/LIFT/PSI 统一在 score 上计算(AGENT/modeling_agent.md「score 口径」)
# 裁决(2026-12-04):random_state 为搜索维度,同值两用(划分种子+LightGBM seed);TPE_seed 独立默认 42;
# oot 不参与寻参仅报告,oot 空/单类 → oot 指标与含 oot 的 PSI null+warning
import copy
import json
import math
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score, roc_curve
from sklearn.model_selection import train_test_split

from conftest import ROOT, RUN
from bayes_search import bayes_search
from common.artifact import BusinessError, InvalidDataError

FEATS = ["f_signal", "f_noise"]
POINTS = [0.01, 0.05, 0.1, 0.9, 0.95, 0.99]
SPACE = {"num_leaves": [2, 8, "int"], "learning_rate": [0.05, 0.2, "log"],
         "random_state": [0, 2147483647, "int"]}
CFG = {
    "data": {"target_col": "target", "model_split": {"test_size": 0.3}},
    "binning": {"psi_bins": 5, "eval_bins": 5},
    "score": {"expn": 150, "intv": 300, "eps": 1e-6},
    "shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2},
    "search": {"n_trials": 6, "objective": "0.5*test_auc + 0.5*test_ks", "auc_gap_max": 0.05,
               "TPE_seed": 42, "num_boost_round": 30, "early_stopping_rounds": 5,
               "lift_points": POINTS, "search_space": SPACE},
}


def _cfg(**search_overrides):
    c = copy.deepcopy(CFG)
    c["search"].update(search_overrides)
    return c


def _golden_wide():
    """260 行:200 base + 60 oot;f_signal 中等强度信号(避免完美可分)、f_noise 随机"""
    rng = np.random.default_rng(42)
    n = 260
    y = np.tile([0, 1], n // 2)
    return pd.DataFrame({
        "f_signal": y * 10 + rng.normal(scale=1.5, size=n),
        "f_noise": rng.normal(size=n),
        "target": y.astype(float),
        "split": ["base_data"] * 200 + ["test_data"] * 60,
    })


def _setup(sandbox, envelope, wide, selected=None):
    """预置宽表连接(data_join)csv+信封、指标终筛(final_var_select)信封"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    joined = f"runs/{RUN}/data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    envelope("final_var_select", {"selected": FEATS if selected is None else selected})
    return pd.read_csv(sandbox / joined)


def _ref_trial(wide, row):
    """trial0 独立重训参照:同 random_state 划分、同参数(别名映射后)、test 早停,返回 booster 与划分索引"""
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
    return booster, idx_tr, idx_te, X_base, y_base


def _ref_score(pred):
    """概率转分数手算(独立于 calc_score):clip [1e-6,1-1e-6],ln((1-p)/p)*150/ln2-300,向零截断"""
    p = np.clip(pred, 1e-6, 1 - 1e-6)
    return np.array([math.trunc(math.log((1 - v) / v) * 150 / math.log(2) - 300) for v in p], dtype=np.int64)


def _ref_lift(y, score):
    """LIFT 手算:分数升序取前 k=max(1,ceil(p*n))(分数最低=风险最高),lift=子集坏率/整体坏率"""
    ys = y[np.argsort(score, kind="stable")]
    out = {}
    for p in POINTS:
        k = max(1, math.ceil(p * len(y)))
        out[f"{int(round(p * 100))}pct"] = float(ys[:k].mean()) / float(y.mean())
    return out


def _ref_psi(edges, expected_score, actual_score):
    """PSI 手算:统一用 train 分数等频 5 箱边界(口径:三个 PSI 共用 train 边界),逐箱计数,占比 floor 1e-6"""
    k = len(edges) - 1

    def prop(v):
        codes = np.searchsorted(edges[1:-1], v, side="right")
        c = np.bincount(codes, minlength=k).astype(float)
        return np.maximum(c / c.sum(), 1e-6)

    e, a = prop(expected_score), prop(actual_score)
    return float(((a - e) * np.log(a / e)).sum())


def test_trial_columns_and_best(sandbox, envelope):
    """trials=全部 n_trials 行扁平 dict:参数列+入模变量数+树数+KS/AUC/LIFT(18列)/PSI(3列)+形态/排序(6列)+目标值;
    降序排列,best_params=首行参数,study/summary 摘要一致"""
    _setup(sandbox, envelope, _golden_wide())
    results, summary = bayes_search(CFG, RUN)
    rows = results["trials"]
    assert len(rows) == 6
    expected = {"trial_id", "num_leaves", "learning_rate", "random_state",
                "importance_features", "n_trees", "objective_value", "overfit"}
    for s in ("train", "test", "oot"):
        expected |= {f"{s}_ks", f"{s}_auc"} | {f"{s}_lift_{int(round(p * 100))}pct" for p in POINTS}
        expected |= {f"{s}_shape", f"{s}_rank"}
    expected |= {"psi_train_test", "psi_train_oot", "psi_test_oot"}
    for r in rows:
        assert set(r) == expected
        for s in ("train", "test", "oot"):
            assert isinstance(r[f"{s}_shape"], str) and isinstance(r[f"{s}_rank"], str)
    vals = [r["objective_value"] for r in rows]
    assert vals == sorted(vals, reverse=True)
    assert results["best_params"] == {k: rows[0][k] for k in SPACE}
    assert results["features"] == FEATS
    assert results["study"] == {"n_trials": 6, "objective": CFG["search"]["objective"], "TPE_seed": 42,
                                "best_trial_id": rows[0]["trial_id"], "best_value": rows[0]["objective_value"]}
    assert summary == {"features": 2, "n_trials": 6,
                       "best_trial_id": rows[0]["trial_id"], "best_value": rows[0]["objective_value"]}
    assert "warning" not in results


def test_golden_metrics_crosscheck(sandbox, envelope):
    """trial0 同 random_state 独立重训,预测手写公式转 int score:KS/AUC 与 sklearn(-score)对照、
    LIFT 升序/PSI 手算对照,1e-6 内一致;n_trees=best_iteration、importance_features=gain>0 个数"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = bayes_search(CFG, RUN)
    row = next(r for r in results["trials"] if r["trial_id"] == 0)
    booster, idx_tr, idx_te, X_base, y_base = _ref_trial(wide, row)
    best_it = booster.best_iteration
    assert row["n_trees"] == best_it
    gains = booster.feature_importance(importance_type="gain", iteration=best_it)
    assert row["importance_features"] == int((gains > 0).sum())
    is_oot = (wide["split"] == "test_data").to_numpy()
    parts = {"train": (X_base.iloc[idx_tr], y_base[idx_tr]),
             "test": (X_base.iloc[idx_te], y_base[idx_te]),
             "oot": (wide.loc[is_oot, FEATS], wide.loc[is_oot, "target"].to_numpy(dtype=float))}
    scores = {}
    for split, (X, y) in parts.items():
        pred = booster.predict(X, num_iteration=best_it)
        score = _ref_score(pred)
        scores[split] = score
        fpr, tpr, _ = roc_curve(y, -score)
        assert row[f"{split}_auc"] == pytest.approx(roc_auc_score(y, -score), abs=1e-6)
        assert row[f"{split}_ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
        for pct, v in _ref_lift(y, score).items():
            assert row[f"{split}_lift_{pct}"] == pytest.approx(v, abs=1e-6)
    edges = np.unique(np.quantile(scores["train"], np.linspace(0, 1, 6)))
    assert row["psi_train_test"] == pytest.approx(_ref_psi(edges, scores["train"], scores["test"]), abs=1e-6)
    assert row["psi_train_oot"] == pytest.approx(_ref_psi(edges, scores["train"], scores["oot"]), abs=1e-6)
    assert row["psi_test_oot"] == pytest.approx(_ref_psi(edges, scores["test"], scores["oot"]), abs=1e-6)


def test_objective_and_penalty(sandbox, envelope):
    """目标值按行指标复算;auc_gap_max=0 → 全 trial 过拟合、目标值减 1.0"""
    _setup(sandbox, envelope, _golden_wide())
    results, _ = bayes_search(CFG, RUN)
    for r in results["trials"]:
        gap_over = abs(r["train_auc"] - r["test_auc"]) > 0.05
        assert r["overfit"] == gap_over
        base = 0.5 * r["test_auc"] + 0.5 * r["test_ks"]
        assert r["objective_value"] == pytest.approx(base - (1.0 if gap_over else 0.0), abs=1e-6)
    results2, _ = bayes_search(_cfg(auc_gap_max=0), RUN)
    # gap>0 即罚;best_iteration=0 时预测恒定 gap=0,不罚为合法情形
    assert any(r["overfit"] for r in results2["trials"])
    for r in results2["trials"]:
        gap_over = abs(r["train_auc"] - r["test_auc"]) > 0
        assert r["overfit"] == gap_over
        base = 0.5 * r["test_auc"] + 0.5 * r["test_ks"]
        assert r["objective_value"] == pytest.approx(base - (1.0 if gap_over else 0.0), abs=1e-6)


def test_param_ranges(sandbox, envelope):
    """采样值落在 search_space 范围内且类型正确;random_state 为独立采样维度"""
    _setup(sandbox, envelope, _golden_wide())
    results, _ = bayes_search(CFG, RUN)
    for r in results["trials"]:
        assert isinstance(r["num_leaves"], int) and 2 <= r["num_leaves"] <= 8
        assert 0.05 <= r["learning_rate"] <= 0.2
        assert isinstance(r["random_state"], int) and 0 <= r["random_state"] <= 2147483647
    assert len({r["random_state"] for r in results["trials"]}) > 1  # 确为搜索维度而非固定值


def test_reproducible(sandbox, envelope):
    """L3:固定 TPE_seed,同配置重跑两次 results/summary 逐位一致"""
    _setup(sandbox, envelope, _golden_wide())
    r1, s1 = bayes_search(CFG, RUN)
    r2, s2 = bayes_search(CFG, RUN)
    assert r1 == r2 and s1 == s2


def _assert_oot_null(results):
    for r in results["trials"]:
        assert r["oot_ks"] is None and r["oot_auc"] is None
        for p in POINTS:
            assert r[f"oot_lift_{int(round(p * 100))}pct"] is None
        assert r["psi_train_oot"] is None and r["psi_test_oot"] is None
        assert isinstance(r["psi_train_test"], float)
        assert r["oot_shape"] is None and r["oot_rank"] is None
    assert "warning" in results


def test_oot_empty(sandbox, envelope):
    """裁决:oot 空集 → oot 指标与含 oot 的 PSI null+warning,正常落库"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide)
    results, _ = bayes_search(_cfg(n_trials=3), RUN)
    _assert_oot_null(results)


def test_oot_single_class(sandbox, envelope):
    """裁决:oot 标签单一类别 → null+warning"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "test_data", "target"] = 1.0
    _setup(sandbox, envelope, wide)
    results, _ = bayes_search(_cfg(n_trials=3), RUN)
    _assert_oot_null(results)


def test_selected_empty(sandbox, envelope):
    """指标终筛保留清单为空 → business_error"""
    _setup(sandbox, envelope, _golden_wide(), selected=[])
    with pytest.raises(BusinessError) as ei:
        bayes_search(CFG, RUN)
    assert ei.value.code == "business_error"


@pytest.mark.parametrize("mutate", [
    lambda c: c.pop("search"),
    lambda c: c["search"].pop("n_trials"),
    lambda c: c["search"].pop("lift_points"),
    lambda c: c["data"].pop("model_split"),
    lambda c: c["data"]["model_split"].pop("test_size"),
    lambda c: c["binning"].pop("psi_bins"),
    lambda c: c["binning"].pop("eval_bins"),
    lambda c: c["search"]["search_space"].pop("random_state"),
    lambda c: c.pop("score"),
    lambda c: c["score"].pop("expn"),
    lambda c: c["score"].pop("intv"),
    lambda c: c["score"].pop("eps"),
    lambda c: c.pop("shape_rules"),
    lambda c: c["shape_rules"].pop("q_low"),
    lambda c: c["shape_rules"].pop("q_high"),
    lambda c: c["shape_rules"].pop("spread_min"),
    lambda c: c["shape_rules"].pop("pile_max"),
    lambda c: c["shape_rules"].pop("skew_max"),
])
def test_missing_params(sandbox, mutate):
    """必填键缺失 → missing_param(校验先于上游检索,无需预置信封)"""
    c = copy.deepcopy(CFG)
    mutate(c)
    with pytest.raises(BusinessError) as ei:
        bayes_search(c, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("overrides", [
    {"n_trials": 0}, {"n_trials": 1.5}, {"objective": ""}, {"auc_gap_max": -1},
    {"TPE_seed": "42"}, {"num_boost_round": 0}, {"early_stopping_rounds": 1.5},
    {"lift_points": []}, {"lift_points": [0]}, {"lift_points": [1]},
    {"search_space": {}},
    {"search_space": {"num_leaves": [8, 2, "int"], "random_state": [0, 10, "int"]}},
    {"search_space": {"learning_rate": [0, 0.2, "log"], "random_state": [0, 10, "int"]}},
    {"search_space": {"num_leaves": [2.5, 8, "int"], "random_state": [0, 10, "int"]}},
])
def test_invalid_search_params(sandbox, overrides):
    """search 段非法值 → invalid_param"""
    with pytest.raises(BusinessError) as ei:
        bayes_search(_cfg(**overrides), RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("cfg_patch", [
    {"data": {"target_col": "target", "model_split": {"test_size": 1.2}}},
    {"binning": {"psi_bins": 0, "eval_bins": 5}},
    {"binning": {"psi_bins": 5, "eval_bins": 0}},
    {"score": {"expn": 0, "intv": 300, "eps": 1e-6}},
    {"score": {"expn": True, "intv": 300, "eps": 1e-6}},
    {"score": {"expn": 150, "intv": "300", "eps": 1e-6}},
    {"score": {"expn": 150, "intv": 300, "eps": 0}},
    {"score": {"expn": 150, "intv": 300, "eps": 0.5}},
    {"shape_rules": {"q_low": 0, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2}},
    {"shape_rules": {"q_low": 0.9, "q_high": 0.1, "spread_min": 50, "pile_max": 0.05, "skew_max": 2}},
    {"shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": -1, "pile_max": 0.05, "skew_max": 2}},
    {"shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 1, "skew_max": 2}},
    {"shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": -1}},
])
def test_invalid_other_params(sandbox, cfg_patch):
    """model_split.test_size / binning / score / shape_rules 非法 → invalid_param"""
    c = copy.deepcopy(CFG)
    c.update(cfg_patch)
    with pytest.raises(BusinessError) as ei:
        bayes_search(c, RUN)
    assert ei.value.code == "invalid_param"


def test_feature_column_missing(sandbox, envelope):
    """selected 指标列在宽表缺失 → invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="f_noise"):
        bayes_search(CFG, RUN)


def test_base_empty(sandbox, envelope):
    """base_data 空集 → invalid_data"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "test_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="base_data"):
        bayes_search(CFG, RUN)


def test_base_single_class(sandbox, envelope):
    """base_data 标签单一类别 → invalid_data"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "base_data", "target"] = 0.0
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="base_data"):
        bayes_search(CFG, RUN)


def test_upstream_missing(sandbox):
    """final_var_select 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="final_var_select"):
        bayes_search(CFG, RUN)


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "bayes_search.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=120)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params(13 键)/summary 合法"""
    _setup(sandbox, envelope, _golden_wide())
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_bayes_search.json"
    assert s["summary"]["n_trials"] == 6 and s["summary"]["features"] == 2
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "bayes_search" and env["tool"] == "tools/bayes_search.py"
    assert env["params"] == {
        "search.n_trials": 6, "search.objective": CFG["search"]["objective"],
        "search.auc_gap_max": 0.05, "search.TPE_seed": 42, "search.search_space": SPACE,
        "search.num_boost_round": 30, "search.early_stopping_rounds": 5,
        "search.lift_points": POINTS, "data.model_split": {"test_size": 0.3},
        "score": CFG["score"], "shape_rules": CFG["shape_rules"],
        "binning.eval_bins": 5, "binning.psi_bins": 5}
    assert len(env["results"]["trials"]) == 6


def test_cli_business_error(sandbox, envelope, cfg):
    """CLI selected 空:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope, _golden_wide(), selected=[])
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_bayes_search.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI 特征列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_bayes_search.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_all_nan_feature(sandbox, envelope):
    """AGENTS 8.1 边界:全缺失特征列 → LightGBM 原生支持 NaN,寻参正常完成;
    全缺失列无有效分裂 gain=0 → importance_features<=2;三群体 AUC/KS 有限值;oot 正常无 warning"""
    wide = _golden_wide()
    wide["f_nan"] = np.nan
    _setup(sandbox, envelope, wide, selected=FEATS + ["f_nan"])
    results, summary = bayes_search(_cfg(n_trials=3), RUN)
    assert results["features"] == FEATS + ["f_nan"]
    assert summary["features"] == 3
    for r in results["trials"]:
        assert r["importance_features"] <= 2
        for s in ("train", "test", "oot"):
            assert isinstance(r[f"{s}_auc"], float) and math.isfinite(r[f"{s}_auc"])
            assert isinstance(r[f"{s}_ks"], float) and math.isfinite(r[f"{s}_ks"])
    assert "warning" not in results


def test_constant_feature(sandbox, envelope):
    """AGENTS 8.1 边界:单一值特征列 → 无有效分裂 gain=0,寻参正常完成,
    importance_features<=2,三群体 AUC/KS 有限值,无 warning"""
    wide = _golden_wide()
    wide["f_const"] = 7.0
    _setup(sandbox, envelope, wide, selected=FEATS + ["f_const"])
    results, summary = bayes_search(_cfg(n_trials=3), RUN)
    assert results["features"] == FEATS + ["f_const"]
    assert summary["features"] == 3
    for r in results["trials"]:
        assert r["importance_features"] <= 2
        for s in ("train", "test", "oot"):
            assert isinstance(r[f"{s}_auc"], float) and math.isfinite(r[f"{s}_auc"])
            assert isinstance(r[f"{s}_ks"], float) and math.isfinite(r[f"{s}_ks"])
    assert "warning" not in results


def test_single_month(sandbox, envelope):
    """AGENTS 8.1 边界:单月数据 → 全 base、oot 空集 → oot 指标与含 oot 的 PSI null+warning,正常落库"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    wide["month"] = 202512
    _setup(sandbox, envelope, wide)
    results, _ = bayes_search(_cfg(n_trials=3), RUN)
    _assert_oot_null(results)
