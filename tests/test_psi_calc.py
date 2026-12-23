# -*- coding: utf-8 -*-
# tests/test_psi_calc.py — L1 金样本:PSI统计(psi_stats)真实实现 tools/psi_calc.py
# 金样本为 tmp_path 合成宽表 csv,四口径 PSI 全部手算;toad.metrics.PSI 交叉对照;只用合成数据(AGENTS.md 8.2)
# 划分映射:split==base_data → train+test,split==test_data → oot;逐对比较以 expected 群体独立切分
import json
import math
import subprocess
import sys

import numpy as np
import pytest
import toad

from conftest import ROOT, RUN
from psi_calc import _pair_psi, psi_calc
from common.artifact import BusinessError, InvalidDataError
from common.binning import apply_bins, equal_freq_bins

# 金样本宽表 12 行,3 个月(202511/202512 base,202602 oot),psi_bins=2:
# f1 逐月 [1,2,3,4]/[1,1,4,4]/[1,2,2,4];f2 [5,空,5,5]/[5,5,5,5]/[5,5,空,空];f3 常量 9
WIDE_CSV = (
    "id,month,target,split,f1,f2,f3\n"
    "1,202511,0,base_data,1,5,9\n"
    "2,202511,1,base_data,2,,9\n"
    "3,202511,0,base_data,3,5,9\n"
    "4,202511,1,base_data,4,5,9\n"
    "5,202512,0,base_data,1,5,9\n"
    "6,202512,1,base_data,1,5,9\n"
    "7,202512,0,base_data,4,5,9\n"
    "8,202512,1,base_data,4,5,9\n"
    "9,202602,0,test_data,1,5,9\n"
    "10,202602,1,test_data,2,5,9\n"
    "11,202602,0,test_data,2,,9\n"
    "12,202602,1,test_data,4,,9\n"
)

PSI_Q = 0.25 * math.log(3)  # e=[.5,.5] a=[.75,.25] 的手算 PSI


def _roles(spec):
    return [{"file_key": fk, "column": c, "role": r, "join_key": None, "new_name": c}
            for c, r, fk in spec]


BASE_ROLES = _roles([("f1", "feature", "x1"), ("f2", "feature", "x1"), ("f3", "feature", "x1"),
                     ("id", "id_number", "y"), ("month", "month", "y"), ("target", "target", "y")])


def _cfg(n=2):
    return {"binning": {"psi_bins": n}, "data": {"month_col": "month"}}


def _setup(sandbox, envelope, wide=WIDE_CSV, roles=None, with_join=True):
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    p = sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv"
    p.write_text(wide, encoding="utf-8")
    if with_join:
        envelope("data_join", {"wide_path": str(p)})
    envelope("column_role_infer", {"user_confirmed": True,
                                   "column_roles": roles if roles is not None else BASE_ROLES})


def _row(results, feature):
    return next(r for r in results["features"] if r["feature"] == feature)


def test_golden_f1_four_scopes(sandbox, envelope):
    """金样本手算:f1 主口径 base 边界 [1,2.5,4] 计数 [4,4] vs oot [3,1] → 0.25*ln3;
    adjacent/vs_first/vs_last 序列各 2 项,max 均 0.25*ln3;逐对独立切分(vs_last 基准 m3 边界 [1,2,4])"""
    _setup(sandbox, envelope)
    results, summary = psi_calc(_cfg(), RUN)
    r = _row(results, "f1")
    assert r["file_name"] == "x1"
    assert r["psi_train_test_vs_oot"] == pytest.approx(PSI_Q, abs=1e-6)
    assert r["psi_adjacent_month_max"] == pytest.approx(PSI_Q, abs=1e-6)
    assert r["psi_vs_first_month_max"] == pytest.approx(PSI_Q, abs=1e-6)
    assert r["psi_vs_last_month_max"] == pytest.approx(PSI_Q, abs=1e-6)
    det = r["monthly_detail"]
    assert [(d["month"], pytest.approx(d["psi"], abs=1e-6)) for d in det["adjacent_month"]] == \
        [(202512, 0.0), (202602, PSI_Q)]
    assert [(d["month"], pytest.approx(d["psi"], abs=1e-6)) for d in det["vs_first_month"]] == \
        [(202512, 0.0), (202602, PSI_Q)]
    assert [(d["month"], pytest.approx(d["psi"], abs=1e-6)) for d in det["vs_last_month"]] == \
        [(202511, 0.0), (202512, PSI_Q)]
    assert summary == {"features": 3, "months": 3, "warnings": 0}


def test_golden_f2_missing_bin(sandbox, envelope):
    """金样本手算:f2 常量单箱 [5,5]+missing 箱;主口径 base 计数 [7,1] vs oot [2,2]
    → (0.5−0.875)ln(4/7)+(0.5−0.125)ln4 = 0.375*ln7"""
    _setup(sandbox, envelope)
    results, _ = psi_calc(_cfg(), RUN)
    r = _row(results, "f2")
    assert r["psi_train_test_vs_oot"] == pytest.approx(0.375 * math.log(7), abs=1e-6)


def test_constant_zero(sandbox, envelope):
    """边界:常量列 f3 单箱无 missing,四口径全 0"""
    _setup(sandbox, envelope)
    results, _ = psi_calc(_cfg(), RUN)
    r = _row(results, "f3")
    for k in ["psi_train_test_vs_oot", "psi_adjacent_month_max",
              "psi_vs_first_month_max", "psi_vs_last_month_max"]:
        assert r[k] == pytest.approx(0.0, abs=1e-6)


def test_pair_psi_toad_cross():
    """交叉基准:无零格两群体 3 箱,边界用工具函数重算(禁止解析舍入字符串),
    toad.metrics.PSI(test, base) 对照容差 1e-6"""
    base = np.concatenate([np.linspace(0, 0.9, 50), np.linspace(1, 1.9, 30), np.linspace(2, 2.9, 20)])
    test = np.concatenate([np.linspace(0, 0.9, 20), np.linspace(1, 1.9, 30), np.linspace(2, 2.9, 50)])
    edges = equal_freq_bins(base, 3)
    lb = np.array([f"b{c}" for c in apply_bins(base, edges)])
    lt = np.array([f"b{c}" for c in apply_bins(test, edges)])
    assert _pair_psi(base, test, 3) == pytest.approx(float(toad.metrics.PSI(lt, lb)), abs=1e-6)


def test_single_month(sandbox, envelope):
    """边界裁决:单月数据 → 月度序列为空、三个 max=0.0;oot 空集 → 主口径 null + warning"""
    single = "\n".join(WIDE_CSV.splitlines()[:5]) + "\n"
    _setup(sandbox, envelope, wide=single)
    results, summary = psi_calc(_cfg(), RUN)
    r = _row(results, "f1")
    assert r["psi_train_test_vs_oot"] is None
    assert r["psi_adjacent_month_max"] == 0.0
    assert r["psi_vs_first_month_max"] == 0.0 and r["psi_vs_last_month_max"] == 0.0
    assert r["monthly_detail"] == {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []}
    assert summary["months"] == 1 and summary["warnings"] == 3


def test_oot_empty(sandbox, envelope):
    """边界裁决:oot 空集(两个 base 月)→ 主口径 null + warning;月度序列仍计算"""
    base_only = "\n".join(WIDE_CSV.splitlines()[:9]) + "\n"
    _setup(sandbox, envelope, wide=base_only)
    results, summary = psi_calc(_cfg(), RUN)
    r = _row(results, "f1")
    assert r["psi_train_test_vs_oot"] is None
    assert r["warning"] == "oot 为空集,psi_train_test_vs_oot 置 null"
    assert [(d["month"], d["psi"]) for d in r["monthly_detail"]["adjacent_month"]] == [(202512, 0.0)]
    assert results["warnings"] == ["f1", "f2", "f3"] and summary["warnings"] == 3


def test_all_nan_feature(sandbox, envelope):
    """边界:全缺失列 → 空边界仅 missing 箱,两群体占比均 1 → 四口径全 0"""
    wide = WIDE_CSV.replace(",f3\n", ",f3,f4\n")
    wide = "\n".join(line + "," for line in wide.splitlines()[1:])
    wide = "id,month,target,split,f1,f2,f3,f4\n" + wide + "\n"
    roles = BASE_ROLES + _roles([("f4", "feature", "x1")])
    _setup(sandbox, envelope, wide=wide, roles=roles)
    results, _ = psi_calc(_cfg(), RUN)
    r = _row(results, "f4")
    for k in ["psi_train_test_vs_oot", "psi_adjacent_month_max",
              "psi_vs_first_month_max", "psi_vs_last_month_max"]:
        assert r[k] == pytest.approx(0.0, abs=1e-6)


def test_feature_missing_in_wide(sandbox, envelope):
    """角色表 feature 列在宽表缺失 → InvalidDataError(退出码 4 语义)"""
    _setup(sandbox, envelope, roles=BASE_ROLES + _roles([("f9", "feature", "x1")]))
    with pytest.raises(InvalidDataError, match="f9"):
        psi_calc(_cfg(), RUN)


def test_missing_param(sandbox, envelope):
    """缺 binning.psi_bins → BusinessError code=missing_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        psi_calc({"data": {"month_col": "month"}}, RUN)
    assert ei.value.code == "missing_param"


def test_invalid_param(sandbox, envelope):
    """psi_bins=0 非法 → BusinessError code=invalid_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        psi_calc(_cfg(n=0), RUN)
    assert ei.value.code == "invalid_param"


def test_join_envelope_missing(sandbox, envelope):
    """data_join 信封缺失 → BusinessError(退出码 2 语义)"""
    _setup(sandbox, envelope, with_join=False)
    with pytest.raises(BusinessError):
        psi_calc(_cfg(), RUN)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入连续执行两次,results/summary 逐位一致"""
    _setup(sandbox, envelope)
    r1, s1 = psi_calc(_cfg(), RUN)
    r2, s2 = psi_calc(_cfg(), RUN)
    assert r1 == r2 and s1 == s2


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,params 记录 psi_bins 与 month_col 入参"""
    _setup(sandbox, envelope)
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "psi_calc.py"),
         "--config", cfg(binning={"psi_bins": 2}, data={"month_col": "month"}),
         "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_psi_stats.json"
    assert s["summary"] == {"features": 3, "months": 3, "warnings": 0}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "psi_stats"
    assert env["tool"] == "tools/psi_calc.py"
    assert env["params"] == {"binning.psi_bins": 2, "data.month_col": "month"}


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺参:exit 2,失败信封落 errors/,code=missing_param"""
    _setup(sandbox, envelope)
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "psi_calc.py"),
         "--config", cfg(data={"month_col": "month"}), "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_psi_stats.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"