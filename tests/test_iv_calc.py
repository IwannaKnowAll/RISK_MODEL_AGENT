# -*- coding: utf-8 -*-
# tests/test_iv_calc.py — L1 金样本:IV衰减率统计(iv_decay_stats)真实实现 tools/iv_calc.py
# 金样本为 tmp_path 合成宽表 csv,三口径 IV/衰减率全部手算;只用合成数据(AGENTS.md 8.2)
# 划分映射:split==base_data → train+test,split==test_data → oot(2026-12-03 裁决)
import json
import math
import subprocess
import sys

import pytest

from conftest import ROOT, RUN
from iv_calc import iv_calc
from common.artifact import BusinessError, InvalidDataError

# 金样本宽表 12 行:base 8 行(y=[0,0,1,1,0,1,1,1])+ oot 4 行(y=[0,1,1,0])
# f1 base=[1,1,2,2,3,3,4,4]:2 箱边界 [1,2.5,4],箱 bad/good=[2,2],[3,1];oot 箱 [1,1],[1,1] → iv_oot=0
# f2 base 非空全 7(常量单箱,b5g2)+1 空值(y0);oot 非空 b1g2 + 空值 b1g0
# f3 常量 9:单箱 pb=pg → iv_train_test=0 → 衰减率 null 预警
WIDE_CSV = (
    "id,month,target,split,f1,f2,f3\n"
    "1,202512,0,base_data,1,7,9\n"
    "2,202512,0,base_data,1,7,9\n"
    "3,202512,1,base_data,2,7,9\n"
    "4,202512,1,base_data,2,7,9\n"
    "5,202512,0,base_data,3,,9\n"
    "6,202512,1,base_data,3,7,9\n"
    "7,202512,1,base_data,4,7,9\n"
    "8,202512,1,base_data,4,7,9\n"
    "9,202602,0,test_data,1,7,9\n"
    "10,202602,1,test_data,2,,9\n"
    "11,202602,1,test_data,4,7,9\n"
    "12,202602,0,test_data,4,7,9\n"
)


def _roles(spec):
    return [{"file_key": fk, "column": c, "role": r, "join_key": None, "new_name": c}
            for c, r, fk in spec]


BASE_ROLES = _roles([("f1", "feature", "x1"), ("f2", "feature", "x1"), ("f3", "feature", "x1"),
                     ("id", "id_number", "y"), ("month", "month", "y"), ("target", "target", "y")])


def _cfg(init=2, mx=2):
    return {"binning": {"iv_init_bins": init, "iv_max_bins": mx}, "data": {"target_col": "target"}}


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


def test_golden_f1_three_scopes(sandbox, envelope):
    """金样本手算:f1 边界 [1,2.5,4];iv_tt=(0.4−2/3)ln0.6+(0.6−1/3)ln1.8;
    iv_oot=0(两箱坏率相同);iv_total 箱 [3,3],[4,2];decay=−1;missing 箱 total 0 仍呈现"""
    _setup(sandbox, envelope)
    results, summary = iv_calc(_cfg(), RUN)
    r = _row(results, "f1")
    iv_tt = (0.4 - 2 / 3) * math.log(0.6) + (0.6 - 1 / 3) * math.log(1.8)
    iv_total = (3 / 7 - 3 / 5) * math.log((3 / 7) / (3 / 5)) + (4 / 7 - 2 / 5) * math.log((4 / 7) / (2 / 5))
    assert r["iv_train_test"] == pytest.approx(iv_tt, abs=1e-6)
    assert r["iv_oot"] == pytest.approx(0.0, abs=1e-6)
    assert r["iv_total"] == pytest.approx(iv_total, abs=1e-6)
    assert r["iv_decay_rate"] == pytest.approx(-1.0, abs=1e-6)
    assert r["file_name"] == "x1"
    assert [(b["bin"], b["range"], b["total"], b["bad"], b["good"]) for b in r["bins"]] == [
        (1, "[1.0000,2.5000)", 4, 2, 2), (2, "[2.5000,4.0000]", 4, 3, 1), ("missing", "missing", 0, 0, 0)]
    assert summary == {"features": 3, "warnings": 1}


def test_golden_f2_missing_bin(sandbox, envelope):
    """金样本手算:f2 常量单箱 [7,7]+missing 箱;基准 b5g2/missing b0g1,占比 0 floor 1e-6;
    iv_tt=(1−2/3)ln1.5+(1e-6−1/3)ln(3e-6);oot 非空 b1g2/missing b1g0"""
    _setup(sandbox, envelope)
    results, _ = iv_calc(_cfg(), RUN)
    r = _row(results, "f2")
    iv_tt = (1 - 2 / 3) * math.log(1.5) + (1e-6 - 1 / 3) * math.log(3e-6)
    iv_oot = (0.5 - 1) * math.log(0.5) + (0.5 - 1e-6) * math.log(0.5 / 1e-6)
    assert r["iv_train_test"] == pytest.approx(iv_tt, abs=1e-6)
    assert r["iv_oot"] == pytest.approx(iv_oot, abs=1e-6)
    assert [(b["bin"], b["range"], b["total"], b["bad"], b["good"]) for b in r["bins"]] == [
        (1, "[7.0000,7.0000]", 7, 5, 2), ("missing", "missing", 1, 0, 1)]


def test_chi_merge_path(sandbox, envelope):
    """金样本手算:init 4 箱 [1,1.75,2.5,3.25,4] → 卡方合并至 2 箱 [1,1.75,4]
    (chi(B,C)=chi(C,D)=4/3 先合并 B+C,再 chi(BC,D)=0.6 最小);箱 bad/good=[0,2],[5,1]"""
    _setup(sandbox, envelope)
    results, _ = iv_calc(_cfg(init=4, mx=2), RUN)
    r = _row(results, "f1")
    iv_tt = (1e-6 - 2 / 3) * math.log(1e-6 / (2 / 3)) + (1 - 1 / 3) * math.log(3)
    assert r["iv_train_test"] == pytest.approx(iv_tt, abs=1e-6)
    assert [(b["range"], b["total"], b["bad"], b["good"]) for b in r["bins"]] == [
        ("[1.0000,1.7500)", 2, 0, 2), ("[1.7500,4.0000]", 6, 5, 1), ("missing", 0, 0, 0)]


def test_decay_null_warning(sandbox, envelope):
    """f3 常量列 iv_train_test=0 → 衰减率 null + warning + warnings 名单"""
    _setup(sandbox, envelope)
    results, summary = iv_calc(_cfg(), RUN)
    r = _row(results, "f3")
    assert r["iv_train_test"] == pytest.approx(0.0, abs=1e-6)
    assert r["iv_decay_rate"] is None and r["warning"] == "iv_train_test≈0,衰减率置 null"
    assert results["warnings"] == ["f3"] and summary["warnings"] == 1


def test_oot_empty(sandbox, envelope):
    """边界:oot 空集 → iv_oot=0,衰减率=−1,不报错"""
    base_only = "\n".join(WIDE_CSV.splitlines()[:9]) + "\n"
    _setup(sandbox, envelope, wide=base_only)
    results, _ = iv_calc(_cfg(), RUN)
    r = _row(results, "f1")
    assert r["iv_oot"] == pytest.approx(0.0, abs=1e-6)
    assert r["iv_decay_rate"] == pytest.approx(-1.0, abs=1e-6)


def test_all_nan_feature(sandbox, envelope):
    """边界:全缺失列 → 空边界仅 missing 箱;基准 missing 箱 pb=pg=1 → iv 0 预警"""
    wide = WIDE_CSV.replace(",f3\n", ",f3,f4\n")
    wide = "\n".join(line + "," for line in wide.splitlines()[1:])
    wide = "id,month,target,split,f1,f2,f3,f4\n" + wide + "\n"
    roles = BASE_ROLES + _roles([("f4", "feature", "x1")])
    _setup(sandbox, envelope, wide=wide, roles=roles)
    results, _ = iv_calc(_cfg(), RUN)
    r = _row(results, "f4")
    assert [b["bin"] for b in r["bins"]] == ["missing"]
    assert r["bins"][0]["total"] == 8 and r["iv_train_test"] == pytest.approx(0.0, abs=1e-6)
    assert r["iv_decay_rate"] is None and "f4" in results["warnings"]


def test_feature_missing_in_wide(sandbox, envelope):
    """角色表 feature 列在宽表缺失 → InvalidDataError(退出码 4 语义)"""
    _setup(sandbox, envelope, roles=BASE_ROLES + _roles([("f9", "feature", "x1")]))
    with pytest.raises(InvalidDataError, match="f9"):
        iv_calc(_cfg(), RUN)


def test_missing_param(sandbox, envelope):
    """缺 binning 参数 → BusinessError code=missing_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        iv_calc({"data": {"target_col": "target"}}, RUN)
    assert ei.value.code == "missing_param"


def test_invalid_param(sandbox, envelope):
    """iv_max_bins=0 非法 → BusinessError code=invalid_param"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError) as ei:
        iv_calc(_cfg(mx=0), RUN)
    assert ei.value.code == "invalid_param"


def test_join_envelope_missing(sandbox, envelope):
    """data_join 信封缺失 → BusinessError(退出码 2 语义)"""
    _setup(sandbox, envelope, with_join=False)
    with pytest.raises(BusinessError):
        iv_calc(_cfg(), RUN)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入连续执行两次,results/summary 逐位一致"""
    _setup(sandbox, envelope)
    r1, s1 = iv_calc(_cfg(), RUN)
    r2, s2 = iv_calc(_cfg(), RUN)
    assert r1 == r2 and s1 == s2


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,params 记录 binning 与 target_col 入参"""
    _setup(sandbox, envelope)
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "iv_calc.py"),
         "--config", cfg(binning={"iv_init_bins": 2, "iv_max_bins": 2}, data={"target_col": "target"}),
         "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_iv_decay_stats.json"
    assert s["summary"] == {"features": 3, "warnings": 1}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "iv_decay_stats"
    assert env["tool"] == "tools/iv_calc.py"
    assert env["params"] == {"binning.iv_init_bins": 2, "binning.iv_max_bins": 2, "data.target_col": "target"}


def test_cli_missing_param(sandbox, envelope, cfg):
    """CLI 缺参:exit 2,失败信封落 errors/,code=missing_param"""
    _setup(sandbox, envelope)
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "iv_calc.py"),
         "--config", cfg(data={"target_col": "target"}), "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_iv_decay_stats.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"


def test_label_all_zero(sandbox, envelope):
    """AGENTS 8.1 边界:标签全 0 无明文口径,按占比 floor 1e-6(SMOOTH)优雅退化做结构性断言:
    不报错、各箱 bad=0、三口径 IV 有限且>=0、衰减率有限或 null+warning"""
    lines = WIDE_CSV.splitlines()
    wide = lines[0] + "\n" + "\n".join(
        ",".join([p[0], p[1], "0"] + p[3:]) for p in (ln.split(",") for ln in lines[1:])) + "\n"
    _setup(sandbox, envelope, wide=wide)
    results, summary = iv_calc(_cfg(), RUN)
    assert summary["features"] == 3
    for r in results["features"]:
        assert all(b["bad"] == 0 for b in r["bins"])
        for k in ("iv_train_test", "iv_oot", "iv_total"):
            assert math.isfinite(r[k]) and r[k] >= 0
        d = r["iv_decay_rate"]
        assert d is None or math.isfinite(d)
        if d is None:
            assert r["feature"] in results["warnings"]


def test_single_month(sandbox, envelope):
    """AGENTS 8.1 边界:单月数据(前 4 行全 base 202512)→ oot 空集 → iv_oot=0、衰减率=−1,不报错"""
    single = "\n".join(WIDE_CSV.splitlines()[:5]) + "\n"
    _setup(sandbox, envelope, wide=single)
    results, _ = iv_calc(_cfg(), RUN)
    r = _row(results, "f1")
    assert r["iv_oot"] == pytest.approx(0.0, abs=1e-6)
    assert r["iv_decay_rate"] == pytest.approx(-1.0, abs=1e-6)