# -*- coding: utf-8 -*-
# tests/test_stat_complete.py — L1 金样本:统计量宽表补齐(stat_wide_complete)真实实现 tools/stat_merge.py --phase complete
# 金样本为手工构造合成统计宽表(AGENTS.md 8.2):簇号/gain/K折字段逐格手算;剔除指标合法填 null
# 裁决(2026-12-04):两上游 feature 集合须一致且等于初筛存活集合,不一致 → invalid_data;kept 列缺失 → invalid_data
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT, RUN
from stat_merge import stat_complete
from common.artifact import BusinessError, InvalidDataError

STAT_PATH = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
# 金样本:f1/f2 簇1、f3 簇2;f4 被初筛剔除,六列填 null
GOLDEN_WIDE = pd.DataFrame({
    "file_name": ["fx"] * 4, "feature": ["f1", "f2", "f3", "f4"],
    "iv_total": [0.1, 0.2, 0.3, 0.01], "kept": [True, True, True, False],
    "reason": ["", "", "", "iv_total<0.02"],
})
CLUSTERS = [{"feature": "f1", "cluster_id": 1}, {"feature": "f2", "cluster_id": 1},
            {"feature": "f3", "cluster_id": 2}]
IMPORTANCE = [{"feature": "f1", "gain": 100.0, "gain_ratio": 0.5, "rank": 1,
               "gain_pos_folds": 5, "fold_inclusion_rate": 1.0},
              {"feature": "f2", "gain": 60.0, "gain_ratio": 0.3, "rank": 2,
               "gain_pos_folds": 4, "fold_inclusion_rate": 0.8},
              {"feature": "f3", "gain": 40.0, "gain_ratio": 0.2, "rank": 3,
               "gain_pos_folds": 3, "fold_inclusion_rate": 0.6}]


def _setup(sandbox, envelope, wide=None, clusters=None, importance=None):
    """预置统计宽表 csv+stat_wide_merge 信封、相关性聚簇/预模型重要度信封"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    (GOLDEN_WIDE if wide is None else wide).to_csv(sandbox / STAT_PATH, index=False)
    envelope("stat_wide_merge", {"wide_path": STAT_PATH})
    envelope("correlation_cluster", {"feature_clusters": CLUSTERS if clusters is None else clusters})
    envelope("pre_model_importance", {"importance": IMPORTANCE if importance is None else importance})


def test_golden_complete(sandbox, envelope):
    """金样本:六列逐格手算一致;剔除指标 f4 填 null;null_filled=1;csv 原地更新"""
    _setup(sandbox, envelope)
    results, summary = stat_complete({}, RUN)
    assert results == {"wide_path": STAT_PATH, "n_rows": 4,
                       "added_columns": ["cluster_id", "gain", "gain_ratio", "rank",
                                         "gain_pos_folds", "fold_inclusion_rate"], "null_filled": 1}
    assert summary == {"n_rows": 4, "null_filled": 1}
    df = pd.read_csv(sandbox / STAT_PATH)
    assert df["cluster_id"].tolist()[:3] == [1.0, 1.0, 2.0] and pd.isna(df["cluster_id"].iloc[3])
    assert df["gain"].tolist()[:3] == [100.0, 60.0, 40.0] and pd.isna(df["gain"].iloc[3])
    assert df["gain_ratio"].tolist()[:3] == [0.5, 0.3, 0.2] and pd.isna(df["gain_ratio"].iloc[3])
    assert df["rank"].tolist()[:3] == [1.0, 2.0, 3.0] and pd.isna(df["rank"].iloc[3])
    assert df["gain_pos_folds"].tolist()[:3] == [5.0, 4.0, 3.0] and pd.isna(df["gain_pos_folds"].iloc[3])
    assert df["fold_inclusion_rate"].tolist()[:3] == [1.0, 0.8, 0.6] and pd.isna(df["fold_inclusion_rate"].iloc[3])


def test_kept_reason_preserved(sandbox, envelope):
    """初筛写回的 kept/reason 与原有统计列保留不动"""
    _setup(sandbox, envelope)
    stat_complete({}, RUN)
    df = pd.read_csv(sandbox / STAT_PATH)
    assert df["kept"].astype(str).tolist() == ["True", "True", "True", "False"]
    assert df["reason"].fillna("").tolist() == ["", "", "", "iv_total<0.02"]
    assert df["iv_total"].tolist() == [0.1, 0.2, 0.3, 0.01]


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:两次补齐后 csv 内容一致"""
    _setup(sandbox, envelope)
    stat_complete({}, RUN)
    first = (sandbox / STAT_PATH).read_text(encoding="utf-8")
    stat_complete({}, RUN)
    assert (sandbox / STAT_PATH).read_text(encoding="utf-8") == first


def test_all_kept(sandbox, envelope):
    """无剔除指标:null_filled=0"""
    wide = GOLDEN_WIDE.drop(index=3).reset_index(drop=True)
    _setup(sandbox, envelope, wide=wide)
    results, _ = stat_complete({}, RUN)
    assert results["null_filled"] == 0 and results["n_rows"] == 3


@pytest.mark.parametrize("clusters", [
    CLUSTERS + [{"feature": "f4", "cluster_id": 3}],  # 多出被剔除指标
    CLUSTERS[:2],  # 缺存活指标 f3
])
def test_cluster_set_mismatch(sandbox, envelope, clusters):
    """裁决:correlation_cluster 集合与存活集合不一致 → invalid_data"""
    _setup(sandbox, envelope, clusters=clusters)
    with pytest.raises(InvalidDataError, match="correlation_cluster"):
        stat_complete({}, RUN)


@pytest.mark.parametrize("importance", [
    IMPORTANCE + [{"feature": "f4", "gain": 1.0, "gain_ratio": 0.0, "rank": 4,
                   "gain_pos_folds": 1, "fold_inclusion_rate": 0.2}],
    IMPORTANCE[:2],
])
def test_importance_set_mismatch(sandbox, envelope, importance):
    """裁决:pre_model_importance 集合与存活集合不一致 → invalid_data"""
    _setup(sandbox, envelope, importance=importance)
    with pytest.raises(InvalidDataError, match="pre_model_importance"):
        stat_complete({}, RUN)


def test_kept_column_missing(sandbox, envelope):
    """统计宽表无 kept 列(初筛未跑)→ invalid_data"""
    _setup(sandbox, envelope, wide=GOLDEN_WIDE.drop(columns=["kept", "reason"]))
    with pytest.raises(InvalidDataError, match="kept"):
        stat_complete({}, RUN)


def test_upstream_missing(sandbox, envelope):
    """correlation_cluster 信封缺失 → BusinessError"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    GOLDEN_WIDE.to_csv(sandbox / STAT_PATH, index=False)
    envelope("stat_wide_merge", {"wide_path": STAT_PATH})
    with pytest.raises(BusinessError, match="correlation_cluster"):
        stat_complete({}, RUN)


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "stat_merge.py"), "--phase", "complete",
         "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params/summary 合法"""
    _setup(sandbox, envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_stat_wide_complete.json"
    assert s["summary"] == {"n_rows": 4, "null_filled": 1}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "stat_wide_complete" and env["tool"] == "tools/stat_merge.py"
    assert env["params"] == {}
    assert env["results"]["added_columns"] == ["cluster_id", "gain", "gain_ratio", "rank",
                                               "gain_pos_folds", "fold_inclusion_rate"]


def test_cli_invalid_data(sandbox, envelope, cfg):
    """CLI 集合不一致:exit 4,失败信封落 errors/,code=invalid_data"""
    _setup(sandbox, envelope, clusters=CLUSTERS[:2])
    r = _cli(cfg(), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_stat_wide_complete.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}
