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
from fst_var_select import fst_analysis, fst_var_select
from common.artifact import BusinessError
from common.rules import validate_suggested_rules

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
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    wide_path = f"runs/{RUN}/data/{RUN}_stat_wide.csv"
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
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_stat_wide_merge.json").read_text(encoding="utf-8"))
    assert env["results"]["waterfall"] == results["waterfall"]
    assert env["results"]["wide_path"] == f"runs/{RUN}/data/{RUN}_stat_wide.csv"
    assert not (sandbox / "runs" / RUN / "artifacts" / f"{RUN}_fst_var_select.json").exists()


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
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_stat_wide_merge.json").read_text(encoding="utf-8"))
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
    env_path = sandbox / "runs" / RUN / "artifacts" / f"{RUN}_stat_wide_merge.json"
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
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_stat_wide_merge.json"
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
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_fst_var_select.json"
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
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_fst_var_select.json"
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
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_analysis_fst_var_select.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "fst_var_select" and env["error"]["code"] == "missing_param"
    assert not (sandbox / "runs" / RUN / "errors" / f"{RUN}_fst_var_select.json").exists()


#============== 初筛前置分析(--analyze)三表金样本 ===============
# 手算金样本:iv_total=[0.01..0.06] 6 指标,quantiles=[0.25,0.5,0.75]
# np.quantile 线性插值:阈值 0.0225/0.035/0.0475,>= 存活 4/3/2
# 目标带 loose 0.9→5.4 取 q0.25、balanced 0.5→3 取 q0.5、strict 0.2→1.2 取 q0.75
# 中位数 IV:存活 [0.03..0.06]→0.045、[0.04..0.06]→0.05、[0.05,0.06]→0.055

ANALYSIS_ROWS = [{"file_name": "x1", "feature": f"f{i}", "iv_total": v}
                 for i, v in enumerate([0.01, 0.02, 0.03, 0.04, 0.05, 0.06], start=1)]
ANALYSIS_CFG = {
    "screen_rules": [{"stat": "iv_total", "op": ">=", "value": 0.02, "level": "exclude"}],
    "screen_analysis": {"quantiles": [0.25, 0.5, 0.75],
                        "preset_targets": {"loose": 0.9, "balanced": 0.5, "strict": 0.2}},
}
GOLDEN_OVERVIEW = [{"stat": "iv_total", "count": 6, "null_count": 0,
                    "P25": 0.0225, "P50": 0.035, "P75": 0.0475}]
GOLDEN_SENSITIVITY = [{"stat": "iv_total", "op": ">=", "candidates": [
    {"quantile": 0.25, "threshold": 0.0225, "survivors": 4},
    {"quantile": 0.5, "threshold": 0.035, "survivors": 3},
    {"quantile": 0.75, "threshold": 0.0475, "survivors": 2}]}]
GOLDEN_PRESETS = [
    {"preset": "loose", "preset_cn": "宽松", "target_ratio": 0.9, "quantile_level": 0.25,
     "survivors": 4, "median_iv": 0.045,
     "rules": [{"stat": "iv_total", "op": ">=", "value": 0.0225, "level": "exclude"}]},
    {"preset": "balanced", "preset_cn": "均衡", "target_ratio": 0.5, "quantile_level": 0.5,
     "survivors": 3, "median_iv": 0.05,
     "rules": [{"stat": "iv_total", "op": ">=", "value": 0.035, "level": "exclude"}]},
    {"preset": "strict", "preset_cn": "严格", "target_ratio": 0.2, "quantile_level": 0.75,
     "survivors": 2, "median_iv": 0.055,
     "rules": [{"stat": "iv_total", "op": ">=", "value": 0.0475, "level": "exclude"}]},
]


def test_analysis_golden_tables(sandbox, envelope):
    """三表金样本:分位总览/阈值敏感性/方案对比逐格手算一致(容差 1e-6 内精确相等)"""
    _setup(sandbox, envelope, ANALYSIS_ROWS)
    results, summary = fst_analysis(ANALYSIS_CFG, RUN)
    assert results["quantile_overview"] == GOLDEN_OVERVIEW
    assert results["sensitivity"] == GOLDEN_SENSITIVITY
    assert results["presets"] == GOLDEN_PRESETS
    assert results["user_confirmed"] is False
    assert summary == {"n_features": 6, "n_stats": 1, "n_presets": 3}


def test_analysis_no_side_effect(sandbox, envelope):
    """前置分析不执行筛选:宽表不写 kept/reason,stat_wide_merge 信封不写瀑布;分析信封落 artifacts/"""
    wide_path = _setup(sandbox, envelope, ANALYSIS_ROWS)
    fst_analysis(ANALYSIS_CFG, RUN)
    wide = pd.read_csv(wide_path)
    assert not {"kept", "reason"} & set(wide.columns)
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_stat_wide_merge.json").read_text(encoding="utf-8"))
    assert "waterfall" not in env["results"]
    aenv = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_analysis_fst_var_select.json").read_text(encoding="utf-8"))
    assert aenv["step"] == "fst_var_select" and aenv["status"] == "success"
    assert aenv["results"]["presets"] == GOLDEN_PRESETS
    assert not (sandbox / "runs" / RUN / "artifacts" / f"{RUN}_fst_var_select.json").exists()


@pytest.mark.parametrize("sa", [
    {"quantiles": [], "preset_targets": {"balanced": 0.5}},
    {"quantiles": [0.5, 0.25], "preset_targets": {"balanced": 0.5}},
    {"quantiles": [0, 0.5], "preset_targets": {"balanced": 0.5}},
    {"quantiles": [0.5], "preset_targets": {}},
    {"quantiles": [0.5], "preset_targets": {"balanced": 1.5}},
    {"quantiles": [0.5], "preset_targets": {"balanced": True}},
])
def test_analysis_invalid_config(sandbox, envelope, sa):
    """quantiles 非升序/越界/空、preset_targets 空/越界/bool → invalid_param"""
    _setup(sandbox, envelope, ANALYSIS_ROWS)
    cfg = dict(ANALYSIS_CFG, screen_analysis=sa)
    with pytest.raises(BusinessError) as ei:
        fst_analysis(cfg, RUN)
    assert ei.value.code == "invalid_param"


def test_analysis_missing_screen_analysis(sandbox, envelope):
    """screen_analysis 缺失 → missing_param"""
    _setup(sandbox, envelope, ANALYSIS_ROWS)
    with pytest.raises(BusinessError) as ei:
        fst_analysis({"screen_rules": ANALYSIS_CFG["screen_rules"]}, RUN)
    assert ei.value.code == "missing_param"


#============== LLM suggested_rules 校验(tools/common/rules.py) ===============

SENS = [{"stat": "iv_total", "op": ">=", "candidates": [
    {"quantile": 0.25, "threshold": 0.0225, "survivors": 4},
    {"quantile": 0.5, "threshold": 0.035, "survivors": 3}]}]
BASE_RULES = [{"stat": "iv_total", "op": ">=", "value": 0.02, "level": "exclude"},
              {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}]


def test_suggested_rules_valid():
    """合法:exclude 阈值取自候选,warn 保持 config 现值"""
    sug = [{"stat": "iv_total", "op": ">=", "value": 0.035, "level": "exclude"},
           {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}]
    assert validate_suggested_rules(sug, BASE_RULES, SENS) is None


@pytest.mark.parametrize("sug", [
    [{"stat": "iv_total", "op": ">=", "value": 0.035, "level": "exclude"}],  # 长度不等
    [{"stat": "iv_oot", "op": ">=", "value": 0.035, "level": "exclude"},
     {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}],  # stat 不一致
    [{"stat": "iv_total", "op": ">=", "value": "0.035", "level": "exclude"},
     {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}],  # value 非数值
    [{"stat": "iv_total", "op": ">=", "value": True, "level": "exclude"},
     {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}],  # value bool
    [{"stat": "iv_total", "op": ">=", "value": 0.04, "level": "exclude"},
     {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"}],  # 阈值未取自候选
    [{"stat": "iv_total", "op": ">=", "value": 0.035, "level": "exclude"},
     {"stat": "psi_*", "op": "<=", "value": 0.2, "level": "warn"}],  # warn 阈值被改
])
def test_suggested_rules_invalid(sug):
    """非法建议返回错误信息串"""
    err = validate_suggested_rules(sug, BASE_RULES, SENS)
    assert isinstance(err, str) and err


def test_suggested_rules_uncovered_exclude():
    """exclude 级但敏感性未覆盖的统计量:阈值须与 config 一致"""
    base = [{"stat": "missing_rate", "op": "<=", "value": 0.95, "level": "exclude"}]
    ok = [{"stat": "missing_rate", "op": "<=", "value": 0.95, "level": "exclude"}]
    bad = [{"stat": "missing_rate", "op": "<=", "value": 0.9, "level": "exclude"}]
    assert validate_suggested_rules(ok, base, SENS) is None
    assert validate_suggested_rules(bad, base, SENS)