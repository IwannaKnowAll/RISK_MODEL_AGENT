# -*- coding: utf-8 -*-
# tests/test_model_train.py — L1 金样本:正式建模评估(model_train_eval)真实实现 tools/model_train.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2):同 chosen_params 独立重训对照 KS/AUC/LIFT/PSI(1e-6)
# 裁决(2026-12-04):指标口径对齐 bayes_search trials 行;训练后落 models/{run_id}_model.txt 信封登记 model_path;
# oot 空/单类 → oot 指标/含 oot 的 PSI/oot_bin_table/score_psi null+warning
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
from model_train import model_train
from common.artifact import BusinessError, InvalidDataError

FEATS = ["f_signal", "f_noise"]
POINTS = [0.01, 0.05, 0.1, 0.9, 0.95, 0.99]
CHOSEN = {"num_leaves": 4, "learning_rate": 0.1, "random_state": 7}
CFG = {
    "data": {"target_col": "target", "model_split": {"test_size": 0.3}},
    "binning": {"eval_bins": 5, "psi_bins": 5},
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
    })


def _setup(sandbox, envelope, wide, selected=None, chosen=None):
    """预置宽表连接(data_join)csv+信封、指标终筛(final_var_select)信封、超参挑选(hyperparam_choose)信封"""
    (sandbox / "data").mkdir(exist_ok=True)
    joined = f"data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    envelope("final_var_select", {"selected": FEATS if selected is None else selected})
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


def _ref_lift(y, score):
    """LIFT 手算:降序取前 k=max(1,ceil(p*n)),lift=子集坏率/整体坏率"""
    ys = y[np.argsort(-score, kind="stable")]
    out = {}
    for p in POINTS:
        k = max(1, math.ceil(p * len(y)))
        out[f"{int(round(p * 100))}pct"] = float(ys[:k].mean()) / float(y.mean())
    return out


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
    return expected | {"psi_train_test", "psi_train_oot", "psi_test_oot"}


def test_results_shape_and_summary(sandbox, envelope):
    """results={chosen_params,features,metrics,model_path,oot_bin_table,score_psi};
    metrics 扁平行口径对齐寻参 trials 行(无 trial_id/objective_value/overfit);summary 四键"""
    _setup(sandbox, envelope, _golden_wide())
    results, summary = model_train(CFG, RUN)
    assert set(results) == {"chosen_params", "features", "metrics", "model_path", "oot_bin_table", "score_psi"}
    assert results["chosen_params"] == CHOSEN and results["features"] == FEATS
    assert set(results["metrics"]) == _metric_keys()
    assert results["model_path"] == f"models/{RUN}_model.txt"
    m = results["metrics"]
    assert summary == {"oot_auc": m["oot_auc"], "oot_ks": m["oot_ks"],
                       "score_psi": results["score_psi"], "oot_rows": 60}
    assert "warning" not in results


def test_golden_metrics_crosscheck(sandbox, envelope):
    """同 chosen_params 独立重训:KS/AUC 与 sklearn 对照、LIFT/PSI 手算对照,1e-6 内一致;
    n_trees=best_iteration、importance_features=gain>0 个数"""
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
        scores[split] = pred
        fpr, tpr, _ = roc_curve(y, pred)
        assert m[f"{split}_auc"] == pytest.approx(roc_auc_score(y, pred), abs=1e-6)
        assert m[f"{split}_ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
        for pct, v in _ref_lift(y, pred).items():
            assert m[f"{split}_lift_{pct}"] == pytest.approx(v, abs=1e-6)
    edges = np.unique(np.quantile(scores["train"], np.linspace(0, 1, 6)))
    assert m["psi_train_test"] == pytest.approx(_ref_psi(edges, scores["train"], scores["test"]), abs=1e-6)
    assert m["psi_train_oot"] == pytest.approx(_ref_psi(edges, scores["train"], scores["oot"]), abs=1e-6)
    assert m["psi_test_oot"] == pytest.approx(_ref_psi(edges, scores["test"], scores["oot"]), abs=1e-6)


def test_model_file(sandbox, envelope):
    """A 案:models/{run_id}_model.txt 落盘,lgb.Booster 可加载,特征名=selected,树数=best_iteration,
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


def test_oot_bin_table_and_score_psi(sandbox, envelope):
    """oot_bin_table:oot 分数自身等频 eval_bins 箱,逐箱手算对照;
    score_psi:base 全体分数等频 psi_bins 箱边界套 oot,手算对照"""
    wide = _setup(sandbox, envelope, _golden_wide())
    results, _ = model_train(CFG, RUN)
    booster, idx_tr, idx_te, X_base, y_base = _ref_train(wide)
    best_it = booster.best_iteration
    is_oot = (wide["split"] == "test_data").to_numpy()
    y_oot = wide.loc[is_oot, "target"].to_numpy(dtype=float)
    oot_score = booster.predict(wide.loc[is_oot, FEATS], num_iteration=best_it)
    edges = np.unique(np.quantile(oot_score, np.linspace(0, 1, 6)))
    codes = np.searchsorted(edges[1:-1], oot_score, side="right")
    overall = float(y_oot.mean())
    rows, cum = [], 0
    for i in range(len(edges) - 1):
        mask = codes == i
        total, bad = int(mask.sum()), int(y_oot[mask].sum())
        cum += total
        bad_rate = bad / total if total else 0.0
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "bad_rate": round(bad_rate, 6),
                     "cum_sample_ratio": round(cum / len(y_oot), 6),
                     "lift": round(bad_rate / overall, 6)})
    assert results["oot_bin_table"] == rows
    assert sum(r["total"] for r in rows) == 60
    base_score = booster.predict(X_base, num_iteration=best_it)
    edges_b = np.unique(np.quantile(base_score, np.linspace(0, 1, 6)))
    assert results["score_psi"] == pytest.approx(_ref_psi(edges_b, base_score, oot_score), abs=1e-6)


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
    assert results["oot_bin_table"] is None and results["score_psi"] is None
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
    lambda c: c["data"]["model_split"].pop("test_size"),
    lambda c: c["binning"].pop("eval_bins"),
    lambda c: c["binning"].pop("psi_bins"),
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
])
def test_invalid_other_params(sandbox, cfg_patch):
    """model_split.test_size / binning 非法 → invalid_param"""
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
    """CLI 成功:exit 0,信封 step/tool/params(6 键)/summary 合法"""
    _setup(sandbox, envelope, _golden_wide())
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"artifacts/{RUN}_model_train_eval.json"
    assert s["summary"]["oot_rows"] == 60
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "model_train_eval" and env["tool"] == "tools/model_train.py"
    assert env["params"] == {
        "search.num_boost_round": 30, "search.early_stopping_rounds": 5,
        "search.lift_points": POINTS, "data.model_split": {"test_size": 0.3},
        "binning.eval_bins": 5, "binning.psi_bins": 5}
    assert env["results"]["model_path"] == f"models/{RUN}_model.txt"


def test_cli_business_error(sandbox, envelope, cfg):
    """CLI selected 空:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope, _golden_wide(), selected=[])
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}_model_train_eval.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI 特征列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"errors/{RUN}_model_train_eval.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}