# -*- coding: utf-8 -*-
# tests/test_missing_single.py — L1 金样本:缺失单一值统计(missing_single_stats)真实实现 tools/missing_single.py
# 金样本为 tmp_path 合成宽表 csv,缺失率/单一值率全部手算;只用合成数据(AGENTS.md 8.2)
import json
import subprocess
import sys

import pytest

from conftest import ROOT, RUN
from missing_single import missing_single
from common.artifact import BusinessError, InvalidDataError

# 金样本宽表 4 行:f1=[1,1,2,空]→缺失 0.25、非空最高频 2/3;f2 全空→1.0/1.0;f3 常量→0/1.0
WIDE_CSV = (
    "id,month,target,split,f1,f2,f3\n"
    "1,202512,0,base_data,1,,7\n"
    "2,202512,1,base_data,1,,7\n"
    "3,202601,0,test_data,2,,7\n"
    "4,202601,1,test_data,,,7\n"
)


def _roles(spec):
    return [{"file_key": fk, "column": c, "role": r, "join_key": None, "new_name": c}
            for c, r, fk in spec]


BASE_ROLES = _roles([("f1", "feature", "x1"), ("f2", "feature", "x2"), ("f3", "feature", "x1"),
                     ("id", "id_number", "y"), ("month", "month", "y"), ("target", "target", "y")])


def _setup(sandbox, envelope, wide=WIDE_CSV, roles=None, with_join=True, with_roles=True):
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    p = sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv"
    p.write_text(wide, encoding="utf-8")
    if with_join:
        envelope("data_join", {"wide_path": str(p)})
    if with_roles:
        envelope("column_role_infer", {"user_confirmed": True,
                                       "column_roles": roles if roles is not None else BASE_ROLES})
    return {}


def test_golden_values(sandbox, envelope):
    """金样本手算:f1 缺失 0.25/单一值 2/3,f2 全空 1.0/1.0,f3 常量 0/1.0;file_name 映射正确"""
    cfg = _setup(sandbox, envelope)
    results, summary = missing_single(cfg, RUN)
    rows = results["features"]
    assert summary == {"features": 3}
    assert rows[0] == {"file_name": "x1", "feature": "f1",
                       "missing_rate": 0.25, "single_value_rate": pytest.approx(2 / 3)}
    assert rows[1] == {"file_name": "x2", "feature": "f2", "missing_rate": 1.0, "single_value_rate": 1.0}
    assert rows[2] == {"file_name": "x1", "feature": "f3", "missing_rate": 0.0, "single_value_rate": 1.0}


def test_order_follows_roles(sandbox, envelope):
    """输出顺序保持角色表顺序"""
    cfg = _setup(sandbox, envelope, roles=BASE_ROLES[::-1])
    results, _ = missing_single(cfg, RUN)
    assert [r["feature"] for r in results["features"]] == ["f3", "f2", "f1"]


def test_non_feature_excluded(sandbox, envelope):
    """target/month/id 非 feature 列不入统计"""
    cfg = _setup(sandbox, envelope)
    results, _ = missing_single(cfg, RUN)
    assert {r["feature"] for r in results["features"]} == {"f1", "f2", "f3"}


def test_feature_missing_in_wide(sandbox, envelope):
    """角色表 feature 列在宽表缺失 → InvalidDataError(退出码 4 语义)"""
    roles = BASE_ROLES + _roles([("f9", "feature", "x1")])
    cfg = _setup(sandbox, envelope, roles=roles)
    with pytest.raises(InvalidDataError, match="f9"):
        missing_single(cfg, RUN)


def test_join_envelope_missing(sandbox, envelope):
    """data_join 信封缺失 → BusinessError(退出码 2 语义)"""
    cfg = _setup(sandbox, envelope, with_join=False)
    with pytest.raises(BusinessError):
        missing_single(cfg, RUN)


def test_roles_envelope_missing(sandbox, envelope):
    """角色信封缺失 → BusinessError"""
    cfg = _setup(sandbox, envelope, with_roles=False)
    with pytest.raises(BusinessError):
        missing_single(cfg, RUN)


def test_no_features(sandbox, envelope):
    """无 feature 角色 → 空表,summary 0"""
    cfg = _setup(sandbox, envelope, roles=BASE_ROLES[3:])
    results, summary = missing_single(cfg, RUN)
    assert results == {"features": []} and summary == {"features": 0}


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入连续执行两次,results/summary 逐位一致"""
    cfg = _setup(sandbox, envelope)
    r1, s1 = missing_single(cfg, RUN)
    r2, s2 = missing_single(cfg, RUN)
    assert r1 == r2 and s1 == s2


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,本步无 config 入参 params 为空"""
    _setup(sandbox, envelope)
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "missing_single.py"),
         "--config", cfg(), "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_missing_single_stats.json"
    assert s["summary"] == {"features": 3}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "missing_single_stats"
    assert env["tool"] == "tools/missing_single.py" and env["params"] == {}