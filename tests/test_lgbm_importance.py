# -*- coding: utf-8 -*-
# tests/test_lgbm_importance.py — L1 金样本:预模型重要度(pre_model_importance)真实实现 tools/lgbm_importance.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2):信号特征 gain>0、常量特征 gain=0;gain/AUC/KS 与测试内独立 lgb.train 重训对照
# 裁决(2026-12-03):oot 空集或标签单一类别 → AUC/KS null+warning;总 gain=0 → gain_ratio 全 0 正常落库
import json
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score, roc_curve

from conftest import ROOT, RUN
from lgbm_importance import lgbm_importance
from common.artifact import BusinessError, InvalidDataError

PARAMS = {"objective": "binary", "metric": "auc", "learning_rate": 0.1, "num_leaves": 4,
          "max_depth": 2, "min_data_in_leaf": 1, "seed": 42, "deterministic": True,
          "verbosity": -1, "num_threads": 1, "num_iterations": 30}
CFG = {"data": {"target_col": "target"}, "lgbm": {"pre_model_params": PARAMS}}
FEATS = ["f_signal", "f_const", "f_noise"]


def _golden_wide():
    """80 行:60 base + 20 oot;f_signal 强信号、f_const 常量、f_noise 随机;f_drop 被初筛剔除"""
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
    (sandbox / "data").mkdir(exist_ok=True)
    joined = f"data/{RUN}_joined.csv"
    wide.to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    stat_path = f"data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": list(kept), "kept": list(kept.values())}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    return pd.read_csv(sandbox / joined)


def _ref_train(wide, feats, params):
    """独立重训参照:与工具同参数同数据构造,返回 booster"""
    is_base = (wide["split"] == "base_data").to_numpy()
    dtrain = lgb.Dataset(wide.loc[is_base, feats], label=wide.loc[is_base, "target"].to_numpy(dtype=float))
    return lgb.train(params, dtrain, num_boost_round=params["num_iterations"])


GOLDEN_KEPT = {"f_signal": True, "f_const": True, "f_noise": True, "f_drop": False}


def test_golden_importance(sandbox, envelope):
    """金样本:仅存活 3 指标出行;信号特征 gain>0 居首、常量 gain=0;占比和=1、rank 连续降序"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    results, summary = lgbm_importance(CFG, RUN)
    rows = results["importance"]
    gains = [r["gain"] for r in rows]
    assert gains == sorted(gains, reverse=True)
    assert {r["feature"] for r in rows} == set(FEATS)
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert rows[0]["feature"] == "f_signal" and rows[0]["gain"] > 0
    const = next(r for r in rows if r["feature"] == "f_const")
    assert const["gain"] == 0.0 and const["gain_ratio"] == 0.0
    assert sum(r["gain_ratio"] for r in rows) == pytest.approx(1.0, abs=1e-6)
    assert summary["features"] == 3
    assert summary["oot_auc"] == results["oot_auc"] and summary["oot_ks"] == results["oot_ks"]
    assert 0.5 < results["oot_auc"] <= 1.0 and 0.0 < results["oot_ks"] <= 1.0


def test_gain_crosscheck(sandbox, envelope):
    """gain 与测试内独立 lgb.train 重训 1e-6 内一致;oot AUC/KS 与 sklearn 对照一致"""
    wide = _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    booster = _ref_train(wide, FEATS, PARAMS)
    ref_gain = dict(zip(FEATS, booster.feature_importance(importance_type="gain")))
    for r in results["importance"]:
        assert r["gain"] == pytest.approx(float(ref_gain[r["feature"]]), abs=1e-6)
    is_oot = (wide["split"] == "test_data").to_numpy()
    pred = booster.predict(wide.loc[is_oot, FEATS])
    y_oot = wide.loc[is_oot, "target"].to_numpy(dtype=float)
    fpr, tpr, _ = roc_curve(y_oot, pred)
    assert results["oot_auc"] == pytest.approx(roc_auc_score(y_oot, pred), abs=1e-6)
    assert results["oot_ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)


def test_reproducible(sandbox, envelope):
    """固定 seed/deterministic:同配置重跑两次 results 逐位一致"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    r1, s1 = lgbm_importance(CFG, RUN)
    r2, s2 = lgbm_importance(CFG, RUN)
    assert r1 == r2 and s1 == s2


def test_oot_empty(sandbox, envelope):
    """裁决:oot 空集 → AUC/KS null+warning,正常落库"""
    wide = _golden_wide()
    wide = wide[wide["split"] == "base_data"].reset_index(drop=True)
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, summary = lgbm_importance(CFG, RUN)
    assert results["oot_auc"] is None and results["oot_ks"] is None
    assert "warning" in results
    assert summary["oot_auc"] is None and summary["oot_ks"] is None
    assert len(results["importance"]) == 3


def test_oot_single_class(sandbox, envelope):
    """裁决:oot 标签单一类别 → AUC/KS null+warning"""
    wide = _golden_wide()
    wide.loc[wide["split"] == "test_data", "target"] = 1.0
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    assert results["oot_auc"] is None and results["oot_ks"] is None
    assert "warning" in results


def test_zero_total_gain(sandbox, envelope):
    """裁决:特征全常量 → 模型零分裂,总 gain=0 → gain_ratio 全 0、rank 按存活顺序,正常落库"""
    wide = _golden_wide()
    wide["f_signal"] = 1.0
    wide["f_noise"] = 2.0
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    rows = results["importance"]
    assert [r["feature"] for r in rows] == FEATS
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert all(r["gain"] == 0.0 and r["gain_ratio"] == 0.0 for r in rows)


def test_label_all_zero(sandbox, envelope):
    """边界:标签全 0 → 零分裂 gain 全 0;oot 单一类别 → null+warning"""
    wide = _golden_wide()
    wide["target"] = 0.0
    _setup(sandbox, envelope, wide, GOLDEN_KEPT)
    results, _ = lgbm_importance(CFG, RUN)
    assert all(r["gain"] == 0.0 for r in results["importance"])
    assert results["oot_auc"] is None and "warning" in results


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
        lgbm_importance({"data": {"target_col": "target"}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("p", [[], {}, "x", 1])
def test_invalid_params(sandbox, envelope, p):
    """pre_model_params 非 dict/空 → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p}}, RUN)
    assert ei.value.code == "invalid_param"


def test_missing_num_iterations(sandbox, envelope):
    """num_iterations 缺失 → missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    p = {k: v for k, v in PARAMS.items() if k != "num_iterations"}
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p}}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("it", [0, -1, 1.5, "30", True])
def test_invalid_num_iterations(sandbox, envelope, it):
    """num_iterations 非正整数 → invalid_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    p = dict(PARAMS, num_iterations=it)
    with pytest.raises(BusinessError) as ei:
        lgbm_importance({"lgbm": {"pre_model_params": p}}, RUN)
    assert ei.value.code == "invalid_param"


def test_kept_column_missing(sandbox, envelope):
    """统计宽表无 kept 列(初筛未跑)→ invalid_data"""
    (sandbox / "data").mkdir(exist_ok=True)
    stat_path = f"data/{RUN}_stat_wide.csv"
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
    assert s["status"] == "success" and s["out"] == f"artifacts/{RUN}_pre_model_importance.json"
    assert s["summary"]["features"] == 3
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "pre_model_importance" and env["tool"] == "tools/lgbm_importance.py"
    assert env["params"] == {"lgbm.pre_model_params": PARAMS, "data.target_col": "target"}
    assert [row["rank"] for row in env["results"]["importance"]] == [1, 2, 3]


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI kept 列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    (sandbox / "data").mkdir(exist_ok=True)
    stat_path = f"data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": ["f1"]}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    r = _cli(cfg(**CFG), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"errors/{RUN}_pre_model_importance.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺 lgbm.pre_model_params:exit 2,code=missing_param"""
    _setup(sandbox, envelope, _golden_wide(), GOLDEN_KEPT)
    r = _cli(cfg(data={"target_col": "target"}), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}_pre_model_importance.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"
