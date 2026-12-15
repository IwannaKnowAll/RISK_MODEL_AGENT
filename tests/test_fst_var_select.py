# -*- coding: utf-8 -*-
# tests/test_fst_var_select.py — L1 金样本:规则初筛(fst_var_select)真实实现 tools/fst_var_select.py
# 金样本为手工预置统计宽表(合成数据,AGENTS.md 8.2),默认规则取 config/default_config.json,瀑布/kept/reason 逐格断言
# 裁决(2026-12-03):存活 0 → business_error(退出码 2),不写回宽表/信封
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT, RUN
from fst_var_select import fst_var_select
from common.artifact import BusinessError

DEFAULT_RULES = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))["screen_rules"]

# 金样本:3 指标;x1f2 被 missing_rate 剔除,x2f1 被 psi_adjacent_month_max 剔除且 iv_decay_rate 预警,x1f1 存活
GOLDEN_ROWS = [
    {"file_name": "x1", "feature": "f1", "missing_rate": 0.25, "single_value_rate": 0.5,
     "iv_total": 0.3, "iv_train_test": 0.2, "iv_oot": 0.1, "iv_decay_rate": -0.5,
     "psi_train_test_vs_oot": 0.01, "psi_adjacent_month_max": 0.02,
     "psi_vs_first_month_max": 0.03, "psi_vs_last_month_max": 0.04},
    {"file_name": "x1", "feature": "f2", "missing_rate": 0.96, "single_value_rate": 1.0,
     "iv_total": 0.0, "iv_train_test": 0.0, "iv_oot": 0.0, "iv_decay_rate": None,
     "psi_train_test_vs_oot": None, "psi_adjacent_month_max": 0.0,
     "psi_vs_first_month_max": 0.0, "psi_vs_last_month_max": 0.0},
    {"file_name": "x2", "feature": "f1", "missing_rate": 0.125, "single_value_rate": 0.75,
     "iv_total": 0.4, "iv_train_test": 0.3, "iv_oot": 0.15, "iv_decay_rate": 0.6,
     "psi_train_test_vs_oot": 0.05, "psi_adjacent_month_max": 0.3,
     "psi_vs_first_month_max": 0.07, "psi_vs_last_month_max": 0.08},
]

# 手算瀑布:11 条(gain_ratio 跳过),规则 1 剔 x1f2、规则 8 剔 x2f1
GOLDEN_WATERFALL = [
    {"rule": "missing_rate <= 0.95 (exclude)", "dropped_count": 1, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "single_value_rate <= 0.95 (exclude)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "iv_total >= 0.0001 (exclude)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "iv_train_test >= 0.0001 (exclude)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "iv_oot >= 0.0001 (exclude)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "iv_decay_rate <= 0.5 (warn)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "psi_train_test_vs_oot <= 0.1 (exclude)", "dropped_count": 0, "remaining_count": 2,
     "cumulative_dropped_ratio": 1 / 3},
    {"rule": "psi_adjacent_month_max <= 0.25 (exclude)", "dropped_count": 1, "remaining_count": 1,
     "cumulative_dropped_ratio": 2 / 3},
    {"rule": "psi_vs_first_month_max <= 0.25 (exclude)", "dropped_count": 0, "remaining_count": 1,
     "cumulative_dropped_ratio": 2 / 3},
    {"rule": "psi_vs_last_month_max <= 0.25 (exclude)", "dropped_count": 0, "remaining_count": 1,
     "cumulative_dropped_ratio": 2 / 3},
    {"rule": "psi_* <= 0.1 (warn)", "dropped_count": 0, "remaining_count": 1,
     "cumulative_dropped_ratio": 2 / 3},
]


def _setup(sandbox, envelope, rows=None):
    rows = GOLDEN_ROWS if rows is None else rows
    (sandbox / "data").mkdir(exist_ok=True)
    wide_path = f"data/{RUN}_stat_wide.csv"
    pd.DataFrame(rows).to_csv(sandbox / wide_path, index=False)
    envelope("stat_wide_merge", {"wide_path": wide_path, "n_rows": len(rows),
                                 "stat_columns": [c for c in rows[0] if c not in ("file_name", "feature")]})
    return wide_path


def test_golden_waterfall(sandbox, envelope):
    """金样本:默认 12 规则产 11 条瀑布(gain_ratio 跳过),逐条计数/比例手算一致"""
    _setup(sandbox, envelope)
    results, summary = fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)
    assert results["waterfall"] == GOLDEN_WATERFALL
    assert summary == {"input_features": 3, "survivors": 1}


def test_golden_kept_reason(sandbox, envelope):
    """kept/reason 写回宽表:已剔除指标不再参与后续规则(x1f2 仅 missing_rate 一条理由)"""
    wide_path = _setup(sandbox, envelope)
    fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)
    wide = pd.read_csv(wide_path)
    assert wide["kept"].tolist() == [True, False, False]
    assert wide["reason"].fillna("").tolist() == [
        "",
        "exclude:missing_rate <= 0.95 不满足(missing_rate=0.96)",
        "warn:iv_decay_rate <= 0.5 不满足(iv_decay_rate=0.6);"
        "exclude:psi_adjacent_month_max <= 0.25 不满足(psi_adjacent_month_max=0.3)",
    ]


def test_envelope_writeback_no_new_artifact(sandbox, envelope):
    """瀑布写回 stat_wide_merge 信封 results,原键保留;不新增 fst_var_select artifact"""
    _setup(sandbox, envelope)
    results, _ = fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)
    env = json.loads((sandbox / "artifacts" / RUN / f"{RUN}_stat_wide_merge.json").read_text(encoding="utf-8"))
    assert env["results"]["waterfall"] == results["waterfall"]
    assert env["results"]["wide_path"] == f"data/{RUN}_stat_wide.csv"
    assert not (sandbox / "artifacts" / RUN / f"{RUN}_fst_var_select.json").exists()


def test_null_skip_warn(sandbox, envelope):
    """统计量 null:跳过判定+预警标记,不剔除、不报错"""
    rows = [{"file_name": "x1", "feature": "f1", "iv_decay_rate": None}]
    wide_path = _setup(sandbox, envelope, rows)
    rules = [{"stat": "iv_decay_rate", "op": "<=", "value": 0.5, "level": "exclude"}]
    _, summary = fst_var_select({"screen_rules": rules}, RUN)
    assert summary["survivors"] == 1
    wide = pd.read_csv(wide_path)
    assert wide["kept"].tolist() == [True]
    assert wide["reason"].tolist() == ["warn:iv_decay_rate <= 0.5 取值 null,跳过判定"]


def test_wildcard_psi(sandbox, envelope):
    """psi_* 通配匹配全部 PSI 列,逐列判定,warn 仅标记"""
    rows = [{"file_name": "x1", "feature": "f1", "psi_train_test_vs_oot": 0.05,
             "psi_adjacent_month_max": 0.15, "psi_vs_first_month_max": 0.02, "psi_vs_last_month_max": 0.03}]
    wide_path = _setup(sandbox, envelope, rows)
    rules = [{"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}]
    results, summary = fst_var_select({"screen_rules": rules}, RUN)
    assert summary["survivors"] == 1
    assert results["waterfall"] == [{"rule": "psi_* <= 0.1 (warn)", "dropped_count": 0,
                                     "remaining_count": 1, "cumulative_dropped_ratio": 0.0}]
    wide = pd.read_csv(wide_path)
    assert wide["reason"].tolist() == ["warn:psi_adjacent_month_max <= 0.1 不满足(psi_adjacent_month_max=0.15)"]


def test_unknown_stat_skipped(sandbox, envelope):
    """宽表无对应统计量列的规则跳过,不入瀑布"""
    _setup(sandbox, envelope)
    rules = [{"stat": "nonexist_stat", "op": ">=", "value": 1, "level": "exclude"}]
    results, summary = fst_var_select({"screen_rules": rules}, RUN)
    assert results["waterfall"] == [] and summary["survivors"] == 3


def test_zero_survivors_error(sandbox, envelope):
    """裁决:存活 0 → BusinessError,宽表不写 kept/reason、信封不写 waterfall"""
    wide_path = _setup(sandbox, envelope)
    rules = [{"stat": "iv_total", "op": ">=", "value": 99, "level": "exclude"}]
    with pytest.raises(BusinessError, match="存活指标为 0"):
        fst_var_select({"screen_rules": rules}, RUN)
    wide = pd.read_csv(wide_path)
    assert not {"kept", "reason"} & set(wide.columns)
    env = json.loads((sandbox / "artifacts" / RUN / f"{RUN}_stat_wide_merge.json").read_text(encoding="utf-8"))
    assert "waterfall" not in env["results"]


def test_missing_screen_rules(sandbox, envelope):
    """screen_rules 缺失 → missing_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        fst_var_select({}, RUN)
    assert ei.value.code == "missing_param"


@pytest.mark.parametrize("rule", [
    {"stat": "iv_total", "op": "!=", "value": 0.02, "level": "exclude"},
    {"stat": "iv_total", "op": ">=", "value": "0.02", "level": "exclude"},
    {"stat": "iv_total", "op": ">=", "value": 0.02, "level": "drop"},
    {"stat": "iv_total", "op": "is in list", "value": 0.02, "level": "exclude"},
    {"stat": "iv_total", "op": ">=", "value": 0.02},
])
def test_invalid_rule(sandbox, envelope, rule):
    """非法规则(op/value/level/缺键)→ invalid_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        fst_var_select({"screen_rules": [rule]}, RUN)
    assert ei.value.code == "invalid_param"


def test_upstream_missing(sandbox, envelope):
    """stat_wide_merge 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="stat_wide_merge"):
        fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:重跑后宽表 csv 字节一致,stat_wide_merge 信封除 timestamp 外一致"""
    wide_path = _setup(sandbox, envelope)
    env_path = sandbox / "artifacts" / RUN / f"{RUN}_stat_wide_merge.json"
    r1, s1 = fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)
    wide_first = (sandbox / wide_path).read_bytes()
    env1 = json.loads(env_path.read_text(encoding="utf-8"))
    r2, s2 = fst_var_select({"screen_rules": DEFAULT_RULES}, RUN)
    env2 = json.loads(env_path.read_text(encoding="utf-8"))
    assert r1 == r2 and s1 == s2
    assert (sandbox / wide_path).read_bytes() == wide_first
    env1.pop("timestamp")
    env2.pop("timestamp")
    assert env1 == env2


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "fst_var_select.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,状态行 out 指向 stat_wide_merge 信封,params 记录 screen_rules/screen_options"""
    _setup(sandbox, envelope)
    r = _cli(cfg(screen_rules=DEFAULT_RULES, screen_options={"drop_low_importance": False}), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"artifacts/{RUN}/{RUN}_stat_wide_merge.json"
    assert s["summary"] == {"input_features": 3, "survivors": 1}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "stat_wide_merge" and env["results"]["waterfall"] == GOLDEN_WATERFALL


def test_cli_zero_survivors(sandbox, envelope, cfg):
    """CLI 存活 0:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope)
    rules = [{"stat": "iv_total", "op": ">=", "value": 99, "level": "exclude"}]
    r = _cli(cfg(screen_rules=rules), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}/{RUN}_fst_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "fst_var_select" and env["tool"] == "tools/fst_var_select.py"
    assert env["error"]["code"] == "business_error" and env["results"] == {}
    assert env["params"]["screen_rules"] == rules


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺 screen_rules:exit 2,code=missing_param"""
    _setup(sandbox, envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}/{RUN}_fst_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"


#============== 初筛前置分析(--analyze)失败信封名 ===============

def _cli_analyze(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "fst_var_select.py"), "--config", cfg_path,
         "--run-id", RUN, "--analyze"],
        cwd=sandbox, capture_output=True, text=True, timeout=30)


def test_cli_analyze_missing_param(sandbox, envelope, cfg):
    """CLI --analyze 缺 screen_analysis:exit 2,失败信封落 errors/ 分析信封名(与 server 路由同源)"""
    _setup(sandbox, envelope)
    r = _cli_analyze(cfg(screen_rules=DEFAULT_RULES), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}/{RUN}_analysis_fst_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "fst_var_select" and env["error"]["code"] == "missing_param"
    assert not (sandbox / "errors" / RUN / f"{RUN}_fst_var_select.json").exists()