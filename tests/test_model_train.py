# -*- coding: utf-8 -*-
# tests/test_model_train.py — L1 金样本:正式建模评估(model_train_eval)真实实现 tools/model_train.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2):同 chosen_params 独立重训,预测经手写公式转 int score
# 后对照 KS/AUC/LIFT/PSI(1e-6);KS/AUC/LIFT/PSI 统一在 score 上计算(AGENT/modeling_agent.md「score 口径」)
# 裁决(2026-12-04):指标口径对齐 bayes_search trials 行;训练后落 runs/{run_id}/models/{run_id}_model.txt 信封登记 model_path;
# oot 空/单类 → oot 指标/含 oot 的 PSI/bin_tables.oot/distribution_stats.oot/score_psi null+warning
import copy
import json
import math
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from scipy.stats import skew as scipy_skew
from scipy.stats import gaussian_kde
from sklearn.metrics import roc_auc_score, roc_curve
from sklearn.model_selection import train_test_split

from conftest import ROOT, RUN
from model_train import model_train
from common.artifact import BusinessError, InvalidDataError

FEATS = ["f_signal", "f_noise"]
POINTS = [0.01, 0.05, 0.1, 0.9, 0.95, 0.99]
CHOSEN = {"num_leaves": 4, "learning_rate": 0.1, "random_state": 7}
CFG = {
    "data": {"target_col": "target", "month_col": "month", "model_split": {"test_size": 0.3}},
    "binning": {"eval_bins": 5, "psi_bins": 5, "dist_plot_bins": 20},
    "score": {"expn": 150, "intv": 300, "eps": 1e-6},
    "shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2},
    "search": {"num_boost_round": 30, "early_stopping_rounds": 5, "lift_points": POINTS},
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
        "month": [202511] * 100 + [202512] * 100 + [202601] * 60,
    })


STAT_COLS = ["missing_rate", "iv_total", "iv_train_test", "iv_oot", "psi_train_test_vs_oot", "iv_decay_rate"]


def _stat_wide(feats):
    """统计量宽表金样本:逐特征确定性数值(纯抽取对照基准)"""
    return pd.DataFrame([{"feature": f, **{c: round(0.01 * (i + 1) * (j + 1), 6)
                                           for j, c in enumerate(STAT_COLS)}}
                         for i, f in enumerate(feats)])


def _setup(sandbox, envelope, wide, selected=None, chosen=None, stat_wide=None):
    """预置宽表连接(data_join)csv+信封、指标终筛(final_var_select)信封、超参挑选(hyperparam_choose)信封"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    joined = f"runs/{RUN}/data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    envelope("final_var_select", {"selected": FEATS if selected is None else selected})
    sw = _stat_wide(FEATS if selected is None else selected) if stat_wide is None else stat_wide
    sw_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    sw.to_csv(sandbox / sw_path, index=False)
    envelope("stat_wide_merge", {"wide_path": sw_path})
    envelope("hyperparam_choose", {"chosen_params": CHOSEN if chosen is None else chosen,
                                   "chosen_by": "user", "trial_id": 0, "user_confirmed": True})
    return pd.read_csv(sandbox / joined)


def _ref_train(wide):
    """独立重训参照:同 chosen_params(别名映射后)、同 random_state 划分、test 早停"""
    is_base = (wide["split"] == "base_data").to_numpy()
    X_base = wide.loc[is_base, FEATS]
    y_base = wide.loc[is_base, "target"].to_numpy(dtype=float)
    idx_tr, idx_te = train_test_split(np.arange(len(y_base)), test_size=0.3, random_state=CHOSEN["random_state"])
    params = {"num_leaves": CHOSEN["num_leaves"], "learning_rate": CHOSEN["learning_rate"],
              "seed": CHOSEN["random_state"], "objective": "binary", "metric": "auc",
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


def _ref_effect_row(y, score):
    """效果行手算:total/bad/bad_rate + KS/AUC(sklearn -score)+ LIFT 手算;单类 → KS/AUC/LIFT null"""
    out = {"total": len(y), "bad": int(y.sum()), "bad_rate": float(y.mean())}
    if len(np.unique(y)) < 2:
        out.update({"ks": None, "auc": None})
        out.update({f"lift_{int(round(p * 100))}pct": None for p in POINTS})
        return out
    fpr, tpr, _ = roc_curve(y, -score)
    out["ks"] = float(np.max(tpr - fpr))
    out["auc"] = roc_auc_score(y, -score)
    for pct, v in _ref_lift(y, score).items():
        out[f"lift_{pct}"] = v
    return out


def _assert_effect_row(got, ref):
    """效果行逐键对照:null 严格相等,数值 1e-6"""
    assert set(got) == set(ref)
    for k, v in ref.items():
        if v is None:
            assert got[k] is None
        else:
            assert got[k] == pytest.approx(v, abs=1e-6)


def _ref_psi(edges, expected_score, actual_score):
    """PSI 手算:给定等频边界逐箱计数,占比 floor 1e-6"""
    k = len(edges) - 1

    def prop(v):
        codes = np.searchsorted(edges[1:-1], v, side="right")
        c = np.bincount(codes, minlength=k).astype(float)
        return np.maximum(c / c.sum(), 1e-6)

    e, a = prop(expected_score), prop(actual_score)
    return float(((a - e) * np.log(a / e)).sum())


def _metric_keys():
    expected = {"importance_features", "n_trees"}
    for s in ("train", "test", "oot"):
        expected |= {f"{s}_ks", f"{s}_auc"} | {f"{s}_lift_{int(round(p * 100))}pct" for p in POINTS}
        expected |= {f"{s}_shape", f"{s}_rank"}
    return expected | {"psi_train_test", "psi_train_oot", "psi_test_oot"}


def _ref_bins(y, score):
    """分箱表手算:分数自身等频 eval_bins=5 箱边界,逐箱样本/坏数/坏率/累计占比/lift"""
    edges = np.unique(np.quantile(score, np.linspace(0, 1, 6)))
    codes = np.searchsorted(edges[1:-1], score, side="right")
    overall = float(y.mean())
    rows, cum = [], 0
    for i in range(len(edges) - 1):
        mask = codes == i
        total, bad = int(mask.sum()), int(y[mask].sum())
        cum += total
        bad_rate = bad / total if total else 0.0
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "bad_rate": round(bad_rate, 6),
                     "cum_sample_ratio": round(cum / len(y), 6),
                     "lift": round(bad_rate / overall, 6)})
    return rows


def _ref_dist(y, score):
    """分布统计手算:分位/偏度(scipy 交叉基准)/堆积占比 + shape/rank 标签,数值 round 6"""
    q_low = float(np.quantile(score, 0.1))
    q_high = float(np.quantile(score, 0.9))
    spread = q_high - q_low
    sk = float(scipy_skew(score))
    _, cnt = np.unique(score, return_counts=True)
    pile = float(cnt.max()) / len(score)
    labels = []
    if spread < 50:
        labels.append("高度集中")
    if pile > 0.05:
        labels.append("边界堆积")
    if abs(sk) > 2:
        labels.append("长尾偏斜")
    edges = np.unique(np.quantile(score, np.linspace(0, 1, 6)))
    codes = np.searchsorted(edges[1:-1], score, side="right")
    rates = []
    for i in range(len(edges) - 1):
        mask = codes == i
        rates.append(float(y[mask].sum()) / mask.sum() if mask.sum() else 0.0)
    n = sum(1 for i in range(len(rates) - 1) if rates[i + 1] > rates[i])
    return {"q_low": round(q_low, 6), "q_high": round(q_high, 6), "spread": round(spread, 6),
            "skew": round(sk, 6), "pile_ratio": round(pile, 6),
            "shape": "|".join(labels) if labels else "正常",
            "rank": "单调递减" if n == 0 else f"共{n}箱不单调"}


def test_results_shape_and_summary(sandbox, envelope):
    """results={chosen_params,features,metrics,model_path,bin_tables,distribution_stats,score_psi};
    metrics 扁平行口径对齐寻参 trials 行(无 trial_id/objective_value/overfit);summary 四键"""
    _setup(sandbox, envelope, _golden_wide())
    results, summary = model_train(CFG, RUN)
    assert set(results) == {"chosen_params", "features", "metrics", "model_path",
                            "bin_tables", "distribution_stats", "score_psi",
                            "effect_overall", "effect_monthly", "score_psi_monthly", "score_dist_plots", "feature_info"}
    assert set(results["bin_tables"]) == {"train", "test", "oot"}
    assert set(results["distribution_stats"]) == {"train", "test", "oot"}
    assert results["chosen_params"] == CHOSEN and results["features"] == FEATS
    assert set(results["metrics"]) == _metric_keys()
    assert results["model_path"] == f"runs/{RUN}/models/{RUN}_model.txt"
    m = results["metrics"]
    assert summary == {"oot_auc": m["oot_auc"], "oot_ks": m["oot_ks"],
                       "score_psi": results["score_psi"], "oot_rows": 60}
    assert "warning" not in results


def test_golden_metrics_crosscheck(sandbox, envelope):
    """同 chosen_params 独立重训,预测手写公式转 int score:KS/AUC 与 sklearn(-score)对照、
    LIFT 升序/PSI 手算对照,1e-6 内一致;n_trees=best_iteration、importance_features=gain>0 个数"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    m = results["metrics"]
    booster, idx_tr, idx_te, X_base, y_base = _ref_train(wide)
    best_it = booster.best_iteration
    assert m["n_trees"] == best_it
    gains = booster.feature_importance(importance_type="gain", iteration=best_it)
    assert m["importance_features"] == int((gains > 0).sum())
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
        assert m[f"{split}_auc"] == pytest.approx(roc_auc_score(y, -score), abs=1e-6)
        assert m[f"{split}_ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
        for pct, v in _ref_lift(y, score).items():
            assert m[f"{split}_lift_{pct}"] == pytest.approx(v, abs=1e-6)
    edges = np.unique(np.quantile(scores["train"], np.linspace(0, 1, 6)))
    assert m["psi_train_test"] == pytest.approx(_ref_psi(edges, scores["train"], scores["test"]), abs=1e-6)
    assert m["psi_train_oot"] == pytest.approx(_ref_psi(edges, scores["train"], scores["oot"]), abs=1e-6)
    assert m["psi_test_oot"] == pytest.approx(_ref_psi(edges, scores["test"], scores["oot"]), abs=1e-6)


def test_model_file(sandbox, envelope):
    """A 案:runs/{run_id}/models/{run_id}_model.txt 落盘,lgb.Booster 可加载,特征名=selected,树数=best_iteration,
    加载后预测与评估预测逐位一致"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    path = sandbox / results["model_path"]
    assert path.exists()
    loaded = lgb.Booster(model_file=str(path))
    assert loaded.feature_name() == FEATS
    booster, idx_tr, idx_te, X_base, y_base = _ref_train(wide)
    assert loaded.num_trees() == booster.best_iteration
    pred_ref = booster.predict(X_base.iloc[idx_te], num_iteration=booster.best_iteration)
    np.testing.assert_array_equal(loaded.predict(X_base.iloc[idx_te]), pred_ref)


def test_bin_tables_dist_stats_and_score_psi(sandbox, envelope):
    """bin_tables/distribution_stats:三群体分数自身等频 eval_bins 箱,逐箱/逐项手算对照;
    score_psi:base 全体分数等频 psi_bins 箱边界套 oot,手算对照"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    booster, idx_tr, idx_te, X_base, y_base = _ref_train(wide)
    best_it = booster.best_iteration
    is_oot = (wide["split"] == "test_data").to_numpy()
    parts = {"train": (X_base.iloc[idx_tr], y_base[idx_tr]),
             "test": (X_base.iloc[idx_te], y_base[idx_te]),
             "oot": (wide.loc[is_oot, FEATS], wide.loc[is_oot, "target"].to_numpy(dtype=float))}
    scores = {}
    for split, (X, y) in parts.items():
        score = _ref_score(booster.predict(X, num_iteration=best_it))
        scores[split] = score
        assert results["bin_tables"][split] == _ref_bins(y, score)
        assert results["distribution_stats"][split] == _ref_dist(y, score)
    assert sum(r["total"] for r in results["bin_tables"]["oot"]) == 60
    base_score = _ref_score(booster.predict(X_base, num_iteration=best_it))
    edges_b = np.unique(np.quantile(base_score, np.linspace(0, 1, 6)))
    assert results["score_psi"] == pytest.approx(_ref_psi(edges_b, base_score, scores["oot"]), abs=1e-6)


def test_effect_tables_golden(sandbox, envelope):
    """裁决 2026-12-07:effect_overall=test+oot 合并,effect_monthly=全量逐月(month 升序+Total 行);
    独立重训+手算对照(1e-6),LIFT 单尾 k 口径同 trials"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    booster, idx_tr, idx_te, X_base, y_base = _ref_train(wide)
    best_it = booster.best_iteration
    is_oot = (wide["split"] == "test_data").to_numpy()
    y_oot = wide.loc[is_oot, "target"].to_numpy(dtype=float)
    s_tr = _ref_score(booster.predict(X_base.iloc[idx_tr], num_iteration=best_it))
    s_te = _ref_score(booster.predict(X_base.iloc[idx_te], num_iteration=best_it))
    s_oot = _ref_score(booster.predict(wide.loc[is_oot, FEATS], num_iteration=best_it))
    _assert_effect_row(results["effect_overall"],
                       _ref_effect_row(np.concatenate([y_base[idx_te], y_oot]),
                                       np.concatenate([s_te, s_oot])))
    y_full = np.concatenate([y_base[idx_tr], y_base[idx_te], y_oot])
    s_full = np.concatenate([s_tr, s_te, s_oot])
    m_base = wide.loc[~is_oot, "month"].to_numpy()
    m_full = np.concatenate([m_base[idx_tr], m_base[idx_te], wide.loc[is_oot, "month"].to_numpy()])
    rows = results["effect_monthly"]
    assert [r["month"] for r in rows] == ["Total", 202511, 202512, 202601]
    _assert_effect_row({k: v for k, v in rows[0].items() if k != "month"}, _ref_effect_row(y_full, s_full))
    for r, m in zip(rows[1:], [202511, 202512, 202601]):
        mask = m_full == m
        _assert_effect_row({k: v for k, v in r.items() if k != "month"},
                           _ref_effect_row(y_full[mask], s_full[mask]))


def test_month_column_missing(sandbox, envelope):
    """month 列在宽表缺失 → invalid_data(退出码 4 语义)"""
    wide = _golden_wide().drop(columns=["month"])
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="month"):
        model_train(CFG, RUN)


def test_effect_monthly_single_class(sandbox, envelope):
    """单类月(oot 全 1)→ 该月行 KS/AUC/LIFT null,计数字段正常;effect_overall 仍 test+oot 合并"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "test_data", "target"] = 1.0
    _setup(sandbox, envelope, wide)
    results, _ = model_train(CFG, RUN)
    row = next(r for r in results["effect_monthly"] if r["month"] == 202601)
    assert row["total"] == 60 and row["bad"] == 60 and row["bad_rate"] == 1.0
    assert row["ks"] is None and row["auc"] is None
    for p in POINTS:
        assert row[f"lift_{int(round(p * 100))}pct"] is None
    assert results["effect_overall"]["total"] == 120  # test 60 + oot 60


def test_reproducible(sandbox, envelope):
    """L3:同配置重跑两次 results/summary 逐位一致"""
    _setup(sandbox, envelope, _golden_wide())
    r1, s1 = model_train(CFG, RUN)
    r2, s2 = model_train(CFG, RUN)
    assert r1 == r2 and s1 == s2


def _assert_oot_null(results, summary, oot_rows):
    m = results["metrics"]
    assert m["oot_ks"] is None and m["oot_auc"] is None
    for p in POINTS:
        assert m[f"oot_lift_{int(round(p * 100))}pct"] is None
    assert m["psi_train_oot"] is None and m["psi_test_oot"] is None
    assert isinstance(m["psi_train_test"], float)
    assert m["oot_shape"] is None and m["oot_rank"] is None
    assert results["bin_tables"]["oot"] is None and results["distribution_stats"]["oot"] is None
    assert isinstance(results["bin_tables"]["train"], list)
    assert isinstance(results["distribution_stats"]["train"], dict)
    assert results["score_psi"] is None
    assert results["score_dist_plots"]["oot"] is None
    assert isinstance(results["score_dist_plots"]["total"], dict)  # total=全量,不受 oot 不可用影响
    assert "warning" in results
    assert summary == {"oot_auc": None, "oot_ks": None, "score_psi": None, "oot_rows": oot_rows}


def test_oot_empty(sandbox, envelope):
    """裁决:oot 空集 → oot 相关全 null+warning,正常落库,模型文件仍生成"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide)
    results, summary = model_train(CFG, RUN)
    _assert_oot_null(results, summary, 0)
    assert (sandbox / results["model_path"]).exists()
    assert results["effect_overall"]["total"] == 60  # oot 空 → effect_overall 退化为 test 群体
    assert results["effect_monthly"][0]["total"] == 200


def test_oot_single_class(sandbox, envelope):
    """裁决:oot 标签单一类别 → null+warning"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "test_data", "target"] = 1.0
    _setup(sandbox, envelope, wide)
    results, summary = model_train(CFG, RUN)
    _assert_oot_null(results, summary, 60)


def test_selected_empty(sandbox, envelope):
    """指标终筛保留清单为空 → business_error"""
    _setup(sandbox, envelope, _golden_wide(), selected=[])
    with pytest.raises(BusinessError) as ei:
        model_train(CFG, RUN)
    assert ei.value.code == "business_error"


def test_chosen_missing_random_state(sandbox, envelope):
    """chosen_params 缺 random_state → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), chosen={"num_leaves": 4})
    with pytest.raises(BusinessError) as ei:
        model_train(CFG, RUN)
    assert ei.value.code == "missing_param"


def test_chosen_invalid(sandbox, envelope):
    """chosen_params 非 dict/空 dict → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), chosen={})
    with pytest.raises(BusinessError) as ei:
        model_train(CFG, RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("mutate", [
    lambda c: c.pop("search"),
    lambda c: c["search"].pop("num_boost_round"),
    lambda c: c["search"].pop("early_stopping_rounds"),
    lambda c: c["search"].pop("lift_points"),
    lambda c: c["data"].pop("model_split"),
    lambda c: c["data"].pop("month_col"),
    lambda c: c["data"]["model_split"].pop("test_size"),
    lambda c: c["binning"].pop("eval_bins"),
    lambda c: c["binning"].pop("psi_bins"),
    lambda c: c["binning"].pop("dist_plot_bins"),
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
        model_train(c, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("overrides", [
    {"num_boost_round": 0}, {"early_stopping_rounds": 1.5},
    {"lift_points": []}, {"lift_points": [0]}, {"lift_points": [1]},
])
def test_invalid_search_params(sandbox, overrides):
    """search 段非法值 → invalid_param"""
    with pytest.raises(BusinessError) as ei:
        model_train(_cfg(**overrides), RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("cfg_patch", [
    {"data": {"target_col": "target", "model_split": {"test_size": 1.2}}},
    {"binning": {"eval_bins": 0, "psi_bins": 5}},
    {"binning": {"eval_bins": 5, "psi_bins": 0}},
    {"binning": {"eval_bins": 5, "psi_bins": 5, "dist_plot_bins": 0}},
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
        model_train(c, RUN)
    assert ei.value.code == "invalid_param"


def test_feature_column_missing(sandbox, envelope):
    """selected 指标列在宽表缺失 → invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="f_noise"):
        model_train(CFG, RUN)


def test_base_empty(sandbox, envelope):
    """base_data 空集 → invalid_data"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "test_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="base_data"):
        model_train(CFG, RUN)


def test_base_single_class(sandbox, envelope):
    """base_data 标签单一类别 → invalid_data"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "base_data", "target"] = 0.0
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="base_data"):
        model_train(CFG, RUN)


def test_split_degenerate(sandbox, envelope):
    """base 仅 2 行,划分后 train/test 单类 → invalid_data"""
    wide = _golden_wide()
    wide = pd.concat([wide.iloc[:2], wide.iloc[200:]], ignore_index=True)
    _setup(sandbox, envelope, wide)
    with pytest.raises(InvalidDataError, match="划分后"):
        model_train(CFG, RUN)


def test_upstream_missing(sandbox):
    """hyperparam_choose 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="hyperparam_choose"):
        model_train(CFG, RUN)


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "model_train.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=120)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params(9 键)/summary 合法"""
    _setup(sandbox, envelope, _golden_wide())
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_model_train_eval.json"
    assert s["summary"]["oot_rows"] == 60
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "model_train_eval" and env["tool"] == "tools/model_train.py"
    assert env["params"] == {
        "search.num_boost_round": 30, "search.early_stopping_rounds": 5,
        "search.lift_points": POINTS, "data.model_split": {"test_size": 0.3},
        "data.month_col": "month", "binning.eval_bins": 5, "binning.psi_bins": 5,
        "binning.dist_plot_bins": 20,
        "score": CFG["score"], "shape_rules": CFG["shape_rules"]}
    assert env["results"]["model_path"] == f"runs/{RUN}/models/{RUN}_model.txt"


def test_cli_business_error(sandbox, envelope, cfg):
    """CLI selected 空:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope, _golden_wide(), selected=[])
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_model_train_eval.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI 特征列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_model_train_eval.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_all_nan_feature(sandbox, envelope):
    """AGENTS 8.1 边界:全缺失特征列 → LightGBM 原生支持 NaN,训练评估正常完成;
    全缺失列无有效分裂 gain=0 → importance_features<=2;三群体 AUC/KS 有限值;模型文件生成;无 warning"""
    wide = _golden_wide()
    wide["f_nan"] = np.nan
    _setup(sandbox, envelope, wide, selected=FEATS + ["f_nan"])
    results, _ = model_train(CFG, RUN)
    assert results["features"] == FEATS + ["f_nan"]
    m = results["metrics"]
    assert m["importance_features"] <= 2
    for s in ("train", "test", "oot"):
        assert isinstance(m[f"{s}_auc"], float) and math.isfinite(m[f"{s}_auc"])
        assert isinstance(m[f"{s}_ks"], float) and math.isfinite(m[f"{s}_ks"])
    assert (sandbox / results["model_path"]).exists()
    assert "warning" not in results


def test_constant_feature(sandbox, envelope):
    """AGENTS 8.1 边界:单一值特征列 → 无有效分裂 gain=0,训练评估正常完成,
    importance_features<=2,三群体 AUC/KS 有限值,模型文件生成,无 warning"""
    wide = _golden_wide()
    wide["f_const"] = 7.0
    _setup(sandbox, envelope, wide, selected=FEATS + ["f_const"])
    results, _ = model_train(CFG, RUN)
    assert results["features"] == FEATS + ["f_const"]
    m = results["metrics"]
    assert m["importance_features"] <= 2
    for s in ("train", "test", "oot"):
        assert isinstance(m[f"{s}_auc"], float) and math.isfinite(m[f"{s}_auc"])
        assert isinstance(m[f"{s}_ks"], float) and math.isfinite(m[f"{s}_ks"])
    assert (sandbox / results["model_path"]).exists()
    assert "warning" not in results


def test_single_month(sandbox, envelope):
    """AGENTS 8.1 边界:单月数据 → 全 base、oot 空集 → oot 相关全 null+warning,正常落库,模型文件仍生成"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    wide["month"] = 202512
    _setup(sandbox, envelope, wide)
    results, summary = model_train(CFG, RUN)
    _assert_oot_null(results, summary, 0)
    assert (sandbox / results["model_path"]).exists()


def _ref_full(wide):
    """独立复训参照:全量 train+test+oot score 与 month(口径同 _ref_train)"""
    booster, idx_tr, idx_te, X_base, _ = _ref_train(wide)
    best_it = booster.best_iteration
    is_oot = (wide["split"] == "test_data").to_numpy()
    s_full = np.concatenate([
        _ref_score(booster.predict(X_base.iloc[idx_tr], num_iteration=best_it)),
        _ref_score(booster.predict(X_base.iloc[idx_te], num_iteration=best_it)),
        _ref_score(booster.predict(wide.loc[is_oot, FEATS], num_iteration=best_it))])
    m_base = wide.loc[~is_oot, "month"].to_numpy()
    m_full = np.concatenate([m_base[idx_tr], m_base[idx_te], wide.loc[is_oot, "month"].to_numpy()])
    return s_full, m_full


def test_score_psi_monthly_golden(sandbox, envelope):
    """月度 PSI:独立复训全量 score 逐月,base 等频 psi_bins 边界套两群体手算对照;
    行字段 base/test/base_sample/test_sample/psi,样本数=对应月全量样本数"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    s_full, m_full = _ref_full(wide)
    months = np.unique(m_full)
    groups = {m: s_full[m_full == m] for m in months}

    def ref(base, act):
        edges = np.unique(np.quantile(base, np.linspace(0, 1, 6)))  # psi_bins=5
        return _ref_psi(edges, base, act)

    got = results["score_psi_monthly"]
    sizes = {m.item(): int((m_full == m).sum()) for m in months}
    assert [d["test"] for d in got["adjacent_month"]] == months[1:].tolist()
    assert [d["base"] for d in got["adjacent_month"]] == months[:-1].tolist()
    for i, d in enumerate(got["adjacent_month"]):
        assert d["psi"] == pytest.approx(ref(groups[months[i]], groups[months[i + 1]]), abs=1e-6)
    assert [d["test"] for d in got["vs_first_month"]] == months[1:].tolist()
    assert all(d["base"] == months[0].item() for d in got["vs_first_month"])
    for i, d in enumerate(got["vs_first_month"], start=1):
        assert d["psi"] == pytest.approx(ref(groups[months[0]], groups[months[i]]), abs=1e-6)
    assert [d["test"] for d in got["vs_last_month"]] == months[:-1].tolist()
    assert all(d["base"] == months[-1].item() for d in got["vs_last_month"])
    for i, d in enumerate(got["vs_last_month"]):
        assert d["psi"] == pytest.approx(ref(groups[months[-1]], groups[months[i]]), abs=1e-6)
    for rows in got.values():
        for d in rows:
            assert list(d) == ["base", "test", "base_sample", "test_sample", "psi"]
            assert d["base_sample"] == sizes[d["base"]] and d["test_sample"] == sizes[d["test"]]


def test_score_dist_plots_golden(sandbox, envelope):
    """分布图数据:三群体 np.histogram(bins=20) 与 gaussian_kde 100 点网格缩放对照"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    booster, idx_tr, idx_te, X_base, _ = _ref_train(wide)
    best_it = booster.best_iteration
    is_oot = (wide["split"] == "test_data").to_numpy()
    parts = {"train": X_base.iloc[idx_tr], "test": X_base.iloc[idx_te], "oot": wide.loc[is_oot, FEATS]}
    assert set(results["score_dist_plots"]) == {"total", "train", "test", "oot"}
    s_full, _ = _ref_full(wide)  # total=全量 train+test+oot score
    counts, edges = np.histogram(s_full, bins=20)
    dp = results["score_dist_plots"]["total"]
    assert dp["edges"] == pytest.approx(edges.tolist())
    assert dp["counts"] == counts.tolist()
    lo, hi = float(s_full.min()), float(s_full.max())
    grid = np.linspace(lo, hi, 100)
    ref = gaussian_kde(s_full)(grid) * len(s_full) * (hi - lo) / 20
    assert dp["kde_x"] == pytest.approx(grid.tolist())
    assert dp["kde_y"] == pytest.approx(ref.tolist(), abs=1e-9)
    for s, X in parts.items():
        score = _ref_score(booster.predict(X, num_iteration=best_it))
        dp = results["score_dist_plots"][s]
        counts, edges = np.histogram(score, bins=20)
        assert dp["edges"] == pytest.approx(edges.tolist())
        assert dp["counts"] == counts.tolist()
        lo, hi = float(score.min()), float(score.max())
        grid = np.linspace(lo, hi, 100)
        ref = gaussian_kde(score)(grid) * len(score) * (hi - lo) / 20
        assert dp["kde_x"] == pytest.approx(grid.tolist())
        assert dp["kde_y"] == pytest.approx(ref.tolist(), abs=1e-9)


def test_feature_info_golden(sandbox, envelope):
    """入模变量信息:gain=独立复训 feature_importance('gain'),rank 降序名次;其余列纯抽取统计宽表"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    booster, _, _, _, _ = _ref_train(wide)
    gains = booster.feature_importance(importance_type="gain", iteration=booster.best_iteration)
    order = sorted(range(len(FEATS)), key=lambda i: -gains[i])
    sw = _stat_wide(FEATS).set_index("feature")
    info = results["feature_info"]
    assert [r["rank"] for r in info] == list(range(1, len(FEATS) + 1))
    assert [r["feature"] for r in info] == [FEATS[i] for i in order]
    for r, i in zip(info, order):
        assert r["gain"] == pytest.approx(float(gains[i]), abs=1e-9)
        for c in STAT_COLS:
            assert r[c] == pytest.approx(float(sw.loc[FEATS[i], c]), abs=1e-9)


def test_feature_info_null_passthrough(sandbox, envelope):
    """统计宽表 NaN → null 透传,不重复计算"""
    sw = _stat_wide(FEATS)
    sw.loc[sw["feature"] == "f_noise", "iv_oot"] = np.nan
    _setup(sandbox, envelope, _golden_wide(), stat_wide=sw)
    results, _ = model_train(CFG, RUN)
    row = next(r for r in results["feature_info"] if r["feature"] == "f_noise")
    assert row["iv_oot"] is None


def test_feature_info_missing_row(sandbox, envelope):
    """入模特征在统计宽表缺行 → InvalidDataError(退出码 2)"""
    sw = _stat_wide(FEATS)
    sw = sw[sw["feature"] != "f_noise"]
    _setup(sandbox, envelope, _golden_wide(), stat_wide=sw)
    with pytest.raises(InvalidDataError, match="统计量宽表"):
        model_train(CFG, RUN)


def test_single_month_psi_monthly_empty(sandbox, envelope):
    """单月:score_psi_monthly 三序列为空"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    wide["month"] = 202512
    _setup(sandbox, envelope, wide)
    results, _ = model_train(CFG, RUN)
    assert results["score_psi_monthly"] == {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []}