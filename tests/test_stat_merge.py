# -*- coding: utf-8 -*-
# tests/test_stat_merge.py — L1 金样本:统计量宽表合并(stat_wide_merge)真实实现 tools/stat_merge.py --phase merge
# 金样本为手工预置三统计信封(合成数据,AGENTS.md 8.2),合并结果逐格断言
# 集合一致性裁决(2026-12-03):三表 (file_name, feature) 集合不一致 → InvalidDataError(退出码 4)
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT, RUN
from stat_merge import stat_merge
from common.artifact import BusinessError, InvalidDataError

# 金样本:2 文件 3 指标;missing 帧故意乱序,outer merge 按 (file_name, feature) 排序输出
MISSING_ROWS = [
    {"file_name": "x1", "feature": "f2", "missing_rate": 0.0, "single_value_rate": 1.0},
    {"file_name": "x2", "feature": "f1", "missing_rate": 0.125, "single_value_rate": 0.75},
    {"file_name": "x1", "feature": "f1", "missing_rate": 0.25, "single_value_rate": 0.5},
]
IV_ROWS = [
    {"file_name": "x1", "feature": "f1", "iv_total": 0.3, "iv_train_test": 0.2,
     "iv_oot": 0.1, "iv_decay_rate": -0.5, "bins": [{"bin": 1, "range": "[1,2]"}]},
    {"file_name": "x1", "feature": "f2", "iv_total": 0.0, "iv_train_test": 0.0,
     "iv_oot": 0.0, "iv_decay_rate": None, "bins": [], "warning": "iv_train_test≈0,衰减率置 null"},
    {"file_name": "x2", "feature": "f1", "iv_total": 0.4, "iv_train_test": 0.3,
     "iv_oot": 0.15, "iv_decay_rate": -0.5, "bins": [{"bin": 1, "range": "[3,4]"}]},
]
PSI_ROWS = [
    {"file_name": "x1", "feature": "f1", "psi_train_test_vs_oot": 0.01,
     "psi_adjacent_month_max": 0.02, "psi_vs_first_month_max": 0.03, "psi_vs_last_month_max": 0.04,
     "monthly_detail": {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []}},
    {"file_name": "x1", "feature": "f2", "psi_train_test_vs_oot": None,
     "psi_adjacent_month_max": 0.0, "psi_vs_first_month_max": 0.0, "psi_vs_last_month_max": 0.0,
     "monthly_detail": {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []},
     "warning": "oot 为空集,psi_train_test_vs_oot 置 null"},
    {"file_name": "x2", "feature": "f1", "psi_train_test_vs_oot": 0.05,
     "psi_adjacent_month_max": 0.06, "psi_vs_first_month_max": 0.07, "psi_vs_last_month_max": 0.08,
     "monthly_detail": {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []}},
]

STAT_COLUMNS = ["missing_rate", "single_value_rate",
                "iv_total", "iv_train_test", "iv_oot", "iv_decay_rate",
                "psi_train_test_vs_oot", "psi_adjacent_month_max",
                "psi_vs_first_month_max", "psi_vs_last_month_max"]


def _setup(sandbox, envelope, iv_rows=None, psi_rows=None, with_psi=True):
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    envelope("missing_single_stats", {"features": MISSING_ROWS})
    envelope("iv_decay_stats", {"features": iv_rows if iv_rows is not None else IV_ROWS, "warnings": []})
    if with_psi:
        envelope("psi_stats", {"features": psi_rows if psi_rows is not None else PSI_ROWS, "warnings": []})


def test_golden_merge(sandbox, envelope):
    """金样本:3 行 12 列,outer merge 键排序,统计量逐格一致,明细列剔除"""
    _setup(sandbox, envelope)
    results, summary = stat_merge({}, RUN)
    assert results["wide_path"] == f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    assert results["n_rows"] == 3 and results["stat_columns"] == STAT_COLUMNS
    assert summary == {"n_rows": 3, "stat_columns": 10}
    wide = pd.read_csv(results["wide_path"])
    assert list(wide.columns) == ["file_name", "feature"] + STAT_COLUMNS
    assert list(wide["file_name"]) == ["x1", "x1", "x2"]
    assert list(wide["feature"]) == ["f1", "f2", "f1"]
    assert wide["missing_rate"].tolist() == [0.25, 0.0, 0.125]
    assert wide["single_value_rate"].tolist() == [0.5, 1.0, 0.75]
    assert wide["iv_total"].tolist() == [0.3, 0.0, 0.4]
    assert wide["iv_train_test"].tolist() == [0.2, 0.0, 0.3]
    assert wide["iv_oot"].tolist() == [0.1, 0.0, 0.15]
    assert wide["psi_train_test_vs_oot"].iloc[0] == pytest.approx(0.01)
    assert wide["psi_adjacent_month_max"].tolist() == [0.02, 0.0, 0.06]
    assert wide["psi_vs_first_month_max"].tolist() == [0.03, 0.0, 0.07]
    assert wide["psi_vs_last_month_max"].tolist() == [0.04, 0.0, 0.08]


def test_null_preserved(sandbox, envelope):
    """上游 null(iv_decay_rate/psi 主口径)合并后仍为空,不被填 0"""
    _setup(sandbox, envelope)
    results, _ = stat_merge({}, RUN)
    wide = pd.read_csv(results["wide_path"])
    assert pd.isna(wide["iv_decay_rate"]).tolist() == [False, True, False]
    assert wide["iv_decay_rate"].iloc[0] == pytest.approx(-0.5)
    assert pd.isna(wide["psi_train_test_vs_oot"]).tolist() == [False, True, False]


def test_no_waterfall_keys(sandbox, envelope):
    """results 仅三键,宽表无 kept/reason/waterfall:瀑布表须由规则初筛写回"""
    _setup(sandbox, envelope)
    results, _ = stat_merge({}, RUN)
    assert set(results) == {"wide_path", "n_rows", "stat_columns"}
    wide = pd.read_csv(results["wide_path"])
    assert not {"kept", "reason", "waterfall"} & set(wide.columns)


def test_set_mismatch_less(sandbox, envelope):
    """psi 少一指标 → InvalidDataError(退出码 4 语义),消息含步骤名与差异键"""
    _setup(sandbox, envelope, psi_rows=PSI_ROWS[:2])
    with pytest.raises(InvalidDataError, match="psi_stats"):
        stat_merge({}, RUN)


def test_set_mismatch_more(sandbox, envelope):
    """iv 多一指标 → InvalidDataError,不做静默 null 兜底"""
    extra = IV_ROWS + [{"file_name": "x2", "feature": "f9", "iv_total": 0.1,
                        "iv_train_test": 0.1, "iv_oot": 0.1, "iv_decay_rate": 0.0, "bins": []}]
    _setup(sandbox, envelope, iv_rows=extra)
    with pytest.raises(InvalidDataError, match="iv_decay_stats"):
        stat_merge({}, RUN)


def test_upstream_missing(sandbox, envelope):
    """psi_stats 信封缺失 → BusinessError(退出码 2 语义)"""
    _setup(sandbox, envelope, with_psi=False)
    with pytest.raises(BusinessError, match="psi_stats"):
        stat_merge({}, RUN)


def _cli(cfg_path, sandbox, phase="merge"):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "stat_merge.py"), "--phase", phase,
         "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:两次合并 results/summary 逐位一致,统计宽表 csv 字节一致"""
    _setup(sandbox, envelope)
    r1, s1 = stat_merge({}, RUN)
    first = (sandbox / r1["wide_path"]).read_bytes()
    r2, s2 = stat_merge({}, RUN)
    assert r1 == r2 and s1 == s2
    assert (sandbox / r2["wide_path"]).read_bytes() == first


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,本步零 config 键 params={}"""
    _setup(sandbox, envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_stat_wide_merge.json"
    assert s["summary"] == {"n_rows": 3, "stat_columns": 10}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "stat_wide_merge"
    assert env["tool"] == "tools/stat_merge.py" and env["params"] == {}


def test_cli_mismatch(sandbox, envelope, cfg):
    """CLI 集合不一致:exit 4,失败信封落 errors/,code=invalid_data"""
    _setup(sandbox, envelope, psi_rows=PSI_ROWS[:2])
    r = _cli(cfg(), sandbox)
    assert r.returncode == 4
    s = json.loads(r.stdout.strip())
    assert s["status"] == "invalid_data" and s["out"] == f"runs/{RUN}/errors/{RUN}_stat_wide_merge.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "invalid_data" and env["results"] == {}


def test_cli_upstream_missing(sandbox, envelope, cfg):
    """CLI 上游缺失:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope, with_psi=False)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_stat_wide_merge.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error"


# complete 相位测试见 tests/test_stat_complete.py