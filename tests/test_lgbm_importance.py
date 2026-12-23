# -*- coding: utf-8 -*-
# tests/test_lgbm_importance.py — L1 金样本:预模型重要度(pre_model_importance)真实实现 tools/lgbm_importance.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2):信号特征 gain>0、常量特征 gain=0;gain/cv 指标与测试内独立 KFold 重训对照
# 裁决(2026-12-07):全量宽表 K 折、验证折早停;gain K 折求和归一;gain_pos_folds/fold_inclusion_rate;
# cv_auc/cv_ks=验证折均值,单一类别折跳过,全部折无效→null+warning;总 gain=0→gain_ratio 全 0 正常落库
import json
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score, roc_curve
from sklearn.model_selection import KFold

from conftest import ROOT, RUN
from lgbm_importance import lgbm_importance
from common.artifact import BusinessError, InvalidDataError

PARAMS = {"objective": "binary", "metric": "auc", "learning_rate": 0.1, "num_leaves": 4,
          "max_depth": 2, "min_data_in_leaf": 1, "seed": 42, "deterministic": True,
          "verbosity": -1, "num_threads": 1, "num_iterations": 30}
KFOLD = {"n_splits": 5, "seed": 42, "early_stopping_rounds": 10}
CFG = {"data": {"target_col": "target"}, "lgbm": {"pre_model_params": PARAMS, "kfold": KFOLD}}
FEATS = ["f_signal", "f_const", "f_noise"]


def _golden_wide():
    """80 行:60 base + 20 oot(K 折用全量行);f_signal 强信号、f_const 常量、f_noise 随机;f_drop 被初筛剔除"""
    rng = np.random.default_rng(42)
    n = 80
    y = np.tile([0, 1], n // 2)
    df = pd.DataFrame({
        "f_signal": y * 10 + rng.normal(scale=0.1, size=n),
        "f_const": np.full(n, 5.0),
        "f_noise": rng.normal(size=n),
        "f_drop": rng.normal(size=n),
        "target": y.astype(float),
        "split": ["base_data"] * 60 + ["test_data"] * 20,
    })
    return df


def _setup(sandbox, envelope, wide, kept):
    """预置宽表连接(data_join)csv+信封、统计宽表(含 kept)csv+stat_wide_merge 信封;返回读回的宽表"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    joined = f"runs/{RUN}/data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": list(kept), "kept": list(kept.values())}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    return pd.read_csv(sandbox / joined)


def _ref_cv(wide, feats, params, kfold):
    """独立重算参照:同 KFold 划分同参数逐折重训(验证折早停),汇总 gain/正折数,
    验证折 AUC/KS 用 sklearn 计算后取均值(单一类别折跳过)"""
    x = wide[feats]
    y = wide["target"].to_numpy(dtype=float)
    k = kfold["n_splits"]
    gains = np.zeros(len(feats))
    pos = np.zeros(len(feats), dtype=int)
    aucs, kss = [], []
    kf = KFold(n_splits=k, shuffle=True, random_state=kfold["seed"])
    for tr, va in kf.split(x):
        dtrain = lgb.Dataset(x.iloc[tr], label=y[tr])
        dvalid = lgb.Dataset(x.iloc[va], label=y[va], reference=dtrain)
        booster = lgb.train(params, dtrain, num_boost_round=params["num_iterations"],
                            valid_sets=[dvalid],
                            callbacks=[lgb.early_stopping(kfold["early_stopping_rounds"], verbose=False)])
        g = booster.feature_importance(importance_type="gain")
        gains += g
        pos += (g > 0).astype(int)
        if len(np.unique(y[va])) >= 2:
            pred = booster.predict(x.iloc[va])
            aucs.append(roc_auc_score(y[va], pred))
            fpr, tpr, _ = roc_curve(y[va], pred)
            kss.append(float(np.max(tpr - fpr)))
    return {"gain": dict(zip(feats, gains)), "pos": dict(zip(feats, pos)),
            "cv_auc": float(np.mean(aucs)) if aucs else None,
            "cv_ks": float(np.mean(kss)) if kss else None,
            "valid_folds": len(aucs)}


GOLDEN_KEPT = {"f_signal": True, "f_const": True, "f_noise": True, "f_drop": False}


def test_golden_importance(sandbox, envelope):
    """金样本:仅存活 3 指标出行;信号特征 gain>0 居首且全折入模、常量 gain=0;占比和=1、rank 连续降序"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    results, summary = lgbm_importance(CFG, RUN)
    rows = results["importance"]
    gains = [r["gain"] for r in rows]
    assert gains == sorted(gains, reverse=True)
    assert {r["feature"] for r in rows} == set(FEATS)
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert rows[0]["feature"] == "f_signal" and rows[0]["gain"] > 0
    assert rows[0]["gain_pos_folds"] == KFOLD["n_splits"] and rows[0]["fold_inclusion_rate"] == 1.0
    const = next(r for r in rows if r["feature"] == "f_const")
    assert const["gain"] == 0.0 and const["gain_ratio"] == 0.0
    assert const["gain_pos_folds"] == 0 and const["fold_inclusion_rate"] == 0.0
    assert sum(r["gain_ratio"] for r in rows) == pytest.approx(1.0, abs=1e-6)
    for r in rows:
        assert r["fold_inclusion_rate"] == pytest.approx(r["gain_pos_folds"] / KFOLD["n_splits"])
    assert summary["features"] == 3
    assert summary["cv_auc"] == results["cv_auc"] and summary["cv_ks"] == results["cv_ks"]
    assert 0.5 < results["cv_auc"] <= 1.0 and 0.0 < results["cv_ks"] <= 1.0


def test_gain_crosscheck(sandbox, envelope):
    """gain/正折数与测试内独立 KFold 重训 1e-6 内一致;cv AUC/KS 与 sklearn 逐折均值对照一致"""
    wide = _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    ref = _ref_cv(wide, FEATS, PARAMS, KFOLD)
    assert ref["valid_folds"] == KFOLD["n_splits"]
    for r in results["importance"]:
        assert r["gain"] == pytest.approx(float(ref["gain"][r["feature"]]), abs=1e-6)
        assert r["gain_pos_folds"] == int(ref["pos"][r["feature"]])
    assert results["cv_auc"] == pytest.approx(ref["cv_auc"], abs=1e-6)
    assert results["cv_ks"] == pytest.approx(ref["cv_ks"], abs=1e-6)


def test_reproducible(sandbox, envelope):
    """固定 KFold seed 与 lgbm seed/deterministic:同配置重跑两次 results 逐位一致"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    r1, s1 = lgbm_importance(CFG, RUN)
    r2, s2 = lgbm_importance(CFG, RUN)
    assert r1 == r2 and s1 == s2


def test_single_class_fold_skipped(sandbox, envelope):
    """裁决:某验证折标签单一类别 → 该折跳过不计均值,其余折正常;与独立重算均值一致"""
    wide = _golden_wide()
    kf = KFold(n_splits=KFOLD["n_splits"], shuffle=True, random_state=KFOLD["seed"])
    _, va_idx = next(iter(kf.split(wide)))
    wide.loc[va_idx, "target"] = 1.0
    wide = _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    ref = _ref_cv(wide, FEATS, PARAMS, KFOLD)
    assert ref["valid_folds"] == KFOLD["n_splits"] - 1
    assert results["cv_auc"] == pytest.approx(ref["cv_auc"], abs=1e-6)
    assert results["cv_ks"] == pytest.approx(ref["cv_ks"], abs=1e-6)
    assert "warning" not in results


def test_sample_lt_n_splits(sandbox, envelope):
    """边界:样本数 < n_splits → invalid_data"""
    wide = _golden_wide().head(4)
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    with pytest.raises(InvalidDataError, match="n_splits"):
        lgbm_importance(CFG, RUN)


def test_zero_total_gain(sandbox, envelope):
    """裁决:特征全常量 → 模型零分裂,总 gain=0 → gain_ratio 全 0、rank 按存活顺序、正折数全 0,正常落库"""
    wide = _golden_wide()
    wide["f_signal"] = 1.0
    wide["f_noise"] = 2.0
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    rows = results["importance"]
    assert [r["feature"] for r in rows] == FEATS
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert all(r["gain"] == 0.0 and r["gain_ratio"] == 0.0 for r in rows)
    assert all(r["gain_pos_folds"] == 0 and r["fold_inclusion_rate"] == 0.0 for r in rows)


def test_label_all_zero(sandbox, envelope):
    """边界:标签全 0 → 零分裂 gain 全 0;全部验证折单一类别 → cv null+warning"""
    wide = _golden_wide()
    wide["target"] = 0.0
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, summary = lgbm_importance(CFG, RUN)
    assert all(r["gain"] == 0.0 for r in results["importance"])
    assert results["cv_auc"] is None and results["cv_ks"] is None and "warning" in results
    assert summary["cv_auc"] is None and summary["cv_ks"] is None


def test_nan_feature(sandbox, envelope):
    """缺失值由 lightgbm 原生处理:含 NaN 特征正常训练,gain 有限"""
    wide = _golden_wide()
    wide.loc[wide.index[:10], "f_signal"] = np.nan
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    assert all(np.isfinite(r["gain"]) for r in results["importance"])
    assert results["importance"][0]["feature"] == "f_signal"


def test_missing_params(sandbox, envelope):
    """pre_model_params 缺失 → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"data": {"target_col": "target"}, "lgbm": {"kfold": KFOLD}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("p", [[], {}, "x", 1])
def test_invalid_params(sandbox, envelope, p):
    """pre_model_params 非 dict/空 → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p, "kfold": KFOLD}}, RUN)
    assert ei.value.code == "invalid_param"


def test_missing_num_iterations(sandbox, envelope):
    """num_iterations 缺失 → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    p = {k: v for k, v in PARAMS.items() if k != "num_iterations"}
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p, "kfold": KFOLD}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("it", [0, -1, 1.5, "30", True])
def test_invalid_num_iterations(sandbox, envelope, it):
    """num_iterations 非正整数 → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    p = dict(PARAMS, num_iterations=it)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p, "kfold": KFOLD}}, RUN)
    assert ei.value.code == "invalid_param"


def test_missing_kfold(sandbox, envelope):
    """lgbm.kfold 缺失 → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"data": {"target_col": "target"}, "lgbm": {"pre_model_params": PARAMS}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("k", [[], {}, "x", 1])
def test_invalid_kfold(sandbox, envelope, k):
    """lgbm.kfold 非 dict/空 → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": PARAMS, "kfold": k}}, RUN)
    assert ei.value.code == "invalid_param"


@pytest.mark.parametrize("key", ["n_splits", "seed", "early_stopping_rounds"])
def test_missing_kfold_key(sandbox, envelope, key):
    """kfold 子键缺失 → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    k = {a: b for a, b in KFOLD.items() if a != key}
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": PARAMS, "kfold": k}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("key,val", [
    ("n_splits", 1), ("n_splits", 0), ("n_splits", 1.5), ("n_splits", "5"), ("n_splits", True),
    ("seed", -1), ("seed", 1.5), ("seed", True),
    ("early_stopping_rounds", 0), ("early_stopping_rounds", 1.5), ("early_stopping_rounds", True),
])
def test_invalid_kfold_value(sandbox, envelope, key, val):
    """kfold 子键越界/非整数/bool → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    k = dict(KFOLD, **{key: val})
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": PARAMS, "kfold": k}}, RUN)
    assert ei.value.code == "invalid_param"


def test_kept_column_missing(sandbox, envelope):
    """统计宽表无 kept 列(初筛未跑)→ invalid_data"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": ["f1"]}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    with pytest.raises(InvalidDataError, match="kept"):
        lgbm_importance(CFG, RUN)


def test_feature_column_missing(sandbox, envelope):
    """存活指标列在宽表缺失 → invalid_data"""
    wide = _golden_wide().drop(columns=["f_noise"])
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    with pytest.raises(InvalidDataError, match="f_noise"):
        lgbm_importance(CFG, RUN)


def test_upstream_missing(sandbox, envelope):
    """stat_wide_merge 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="stat_wide_merge"):
        lgbm_importance(CFG, RUN)


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "lgbm_importance.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=60)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params/summary 合法"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_pre_model_importance.json"
    assert s["summary"]["features"] == 3
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "pre_model_importance" and env["tool"] == "tools/lgbm_importance.py"
    assert env["params"] == {"lgbm.pre_model_params": PARAMS, "lgbm.kfold": KFOLD, "data.target_col": "target"}
    assert [row["rank"] for row in env["results"]["importance"]] == [1, 2, 3]


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI kept 列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": ["f1"]}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_pre_model_importance.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺 lgbm.pre_model_params:exit 2,code=missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    r = _cli(cfg(data={"target_col": "target"}, lgbm={"kfold": KFOLD}), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_pre_model_importance.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"