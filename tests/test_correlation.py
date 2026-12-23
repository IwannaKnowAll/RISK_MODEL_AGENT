# -*- coding: utf-8 -*-
# tests/test_correlation.py — L1 金样本:相关性聚簇(correlation_cluster)真实实现 tools/correlation.py
# 金样本为手工构造合成宽表(AGENTS.md 8.2),r 手算(线性变换 r=±1、零协方差 r=0),随机样本与 scipy.stats.pearsonr 对照
# 裁决(2026-12-03):退化对(完整观测<2 或对内零方差)直接跳过;阈值合法域 (0,1],判定严格 |r|>阈值
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest
from scipy.stats import pearsonr

from conftest import ROOT, RUN
from correlation import correlation
from common.artifact import BusinessError, InvalidDataError

CFG = {"corr": {"corr_cluster_r": 0.8}}

# 金样本:f2=2*f1+1(r=1)、f3=-f1(r=-1,绝对值归簇)、f4 与 f1 零协方差(r=0);f5 被初筛剔除不参与
GOLDEN_DATA = {
    "f1": [1, 2, 3, 4, 5, 6],
    "f2": [3, 5, 7, 9, 11, 13],
    "f3": [-1, -2, -3, -4, -5, -6],
    "f4": [1, -2, 1, 1, -2, 1],
    "f5": [7, 7, 8, 8, 9, 9],
}
GOLDEN_KEPT = {"f1": True, "f2": True, "f3": True, "f4": True, "f5": False}
GOLDEN_PAIRS = [
    {"feature_a": "f1", "feature_b": "f2", "r": 1.0},
    {"feature_a": "f1", "feature_b": "f3", "r": -1.0},
    {"feature_a": "f1", "feature_b": "f4", "r": 0.0},
    {"feature_a": "f2", "feature_b": "f3", "r": -1.0},
    {"feature_a": "f2", "feature_b": "f4", "r": 0.0},
    {"feature_a": "f3", "feature_b": "f4", "r": 0.0},
]


def _setup(sandbox, envelope, data, kept):
    """预置宽表连接(data_join)csv+信封、统计宽表(含 kept)csv+stat_wide_merge 信封"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    joined = f"runs/{RUN}/data/{RUN}_joined.csv"
    pd.DataFrame(data).to_csv(sandbox / joined, index=False)
    envelope("data_join", {"wide_path": joined})
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"file_name": ["x1"] * len(kept), "feature": list(kept),
                  "kept": list(kept.values())}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})


def _assert_pairs(actual, expected):
    assert [(p["feature_a"], p["feature_b"]) for p in actual] == [(p["feature_a"], p["feature_b"]) for p in expected]
    for a, e in zip(actual, expected):
        assert a["r"] == pytest.approx(e["r"], abs=1e-6)


def test_golden_pairs_clusters(sandbox, envelope):
    """金样本:6 对 r 手算一致;f1/f2/f3 并簇(含负相关),f4 单例;被剔除 f5 不参与"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    results, summary = correlation(CFG, RUN)
    assert results["threshold"] == 0.8
    _assert_pairs(results["corr_pairs"], GOLDEN_PAIRS)
    assert results["clusters"] == [{"cluster_id": 1, "features": ["f1", "f2", "f3"]},
                                   {"cluster_id": 2, "features": ["f4"]}]
    assert results["feature_clusters"] == [{"feature": "f1", "cluster_id": 1}, {"feature": "f2", "cluster_id": 1},
                                           {"feature": "f3", "cluster_id": 1}, {"feature": "f4", "cluster_id": 2}]
    assert summary == {"features": 4, "clusters": 2}


def test_threshold_strict_gt(sandbox, envelope):
    """阈值 1.0:|r|=1 不满足严格 >,全部单例;对数不变"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    results, summary = correlation({"corr": {"corr_cluster_r": 1.0}}, RUN)
    assert len(results["corr_pairs"]) == 6
    assert summary == {"features": 4, "clusters": 4}
    assert results["clusters"] == [{"cluster_id": i + 1, "features": [f]} for i, f in enumerate(["f1", "f2", "f3", "f4"])]


def test_pairwise_complete(sandbox, envelope):
    """成对完整观测:f1/f2 仅前 3 行成对完整,r=1;f3 全空,涉及对直接跳过"""
    data = {"f1": [1, 2, 3, 4, None], "f2": [2, 4, 6, None, 100], "f3": [None] * 5}
    _setup(sandbox, envelope, data, {"f1": True, "f2": True, "f3": True})
    results, summary = correlation(CFG, RUN)
    _assert_pairs(results["corr_pairs"], [{"feature_a": "f1", "feature_b": "f2", "r": 1.0}])
    assert results["clusters"] == [{"cluster_id": 1, "features": ["f1", "f2"]},
                                   {"cluster_id": 2, "features": ["f3"]}]
    assert summary == {"features": 3, "clusters": 2}


@pytest.mark.parametrize("data", [
    {"f1": [1, 2, 3, None], "f2": [5, 5, 5, 9]},  # 成对完整子集内 f2 零方差
    {"f1": [1, None], "f2": [None, 2]},  # 成对完整观测 0 行
    {"f1": [1, 2], "f2": [3, None]},  # 成对完整观测 1 行
])
def test_degenerate_pair_skip(sandbox, envelope, data):
    """裁决:退化对直接跳过,不入 corr_pairs、不并簇,各自单例"""
    _setup(sandbox, envelope, data, {"f1": True, "f2": True})
    results, summary = correlation(CFG, RUN)
    assert results["corr_pairs"] == []
    assert summary == {"features": 2, "clusters": 2}


def test_single_survivor(sandbox, envelope):
    """单存活指标:无对,自成一簇"""
    _setup(sandbox, envelope, {"f1": [1, 2, 3], "f2": [4, 5, 6]}, {"f1": True, "f2": False})
    results, summary = correlation(CFG, RUN)
    assert results["corr_pairs"] == []
    assert results["clusters"] == [{"cluster_id": 1, "features": ["f1"]}]
    assert summary == {"features": 1, "clusters": 1}


def test_scipy_crosscheck(sandbox, envelope):
    """随机合成样本(固定 seed,含缺失):逐对 r 与 scipy.stats.pearsonr 独立重算 1e-6 内一致"""
    rng = np.random.default_rng(42)
    n = 200
    base = rng.normal(size=n)
    data = {"f1": base, "f2": 0.9 * base + rng.normal(scale=0.3, size=n),
            "f3": rng.normal(size=n), "f4": -base + rng.normal(scale=0.5, size=n), "f5": rng.normal(size=n)}
    df = pd.DataFrame(data)
    df[rng.random(df.shape) < 0.1] = np.nan
    _setup(sandbox, envelope, df.to_dict(orient="list"), {c: True for c in df.columns})
    results, _ = correlation(CFG, RUN)
    expected = []
    cols = list(df.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            sub = df[[a, b]].dropna()
            if len(sub) < 2 or sub[a].nunique() < 2 or sub[b].nunique() < 2:
                continue
            expected.append({"feature_a": a, "feature_b": b, "r": float(pearsonr(sub[a], sub[b])[0])})
    _assert_pairs(results["corr_pairs"], expected)


def test_kept_column_missing(sandbox, envelope):
    """统计宽表无 kept 列(初筛未跑)→ invalid_data"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": ["f1"]}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    with pytest.raises(InvalidDataError, match="kept"):
        correlation(CFG, RUN)


def test_upstream_missing(sandbox, envelope):
    """stat_wide_merge 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="stat_wide_merge"):
        correlation(CFG, RUN)


def test_missing_param(sandbox, envelope):
    """corr.corr_cluster_r 缺失 → missing_param"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        correlation({}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("thr", [0, -0.1, 1.5, "0.8", True])
def test_invalid_param(sandbox, envelope, thr):
    """阈值非数值/越界(合法域 (0,1])→ invalid_param"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    with pytest.raises(BusinessError) as ei:
        correlation({"corr": {"corr_cluster_r": thr}}, RUN)
    assert ei.value.code == "invalid_param"


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "correlation.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入连续执行两次,results/summary 逐位一致"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    r1, s1 = correlation(CFG, RUN)
    r2, s2 = correlation(CFG, RUN)
    assert r1 == r2 and s1 == s2


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params/summary 合法"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    r = _cli(cfg(corr={"corr_cluster_r": 0.8}), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_correlation_cluster.json"
    assert s["summary"] == {"features": 4, "clusters": 2}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "correlation_cluster" and env["tool"] == "tools/correlation.py"
    assert env["params"] == {"corr.corr_cluster_r": 0.8}
    assert env["results"]["clusters"] == [{"cluster_id": 1, "features": ["f1", "f2", "f3"]},
                                          {"cluster_id": 2, "features": ["f4"]}]


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI kept 列缺失:exit 4,失败信封落 errors/,code=invalid_data"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    stat_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    pd.DataFrame({"feature": ["f1"]}).to_csv(sandbox / stat_path, index=False)
    envelope("stat_wide_merge", {"wide_path": stat_path})
    r = _cli(cfg(corr={"corr_cluster_r": 0.8}), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_correlation_cluster.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺 corr.corr_cluster_r:exit 2,code=missing_param"""
    _setup(sandbox, envelope, GOLDEN_DATA, GOLDEN_KEPT)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_correlation_cluster.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"