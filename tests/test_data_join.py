# -*- coding: utf-8 -*-
# tests/test_data_join.py — L1 金样本:宽表连接(data_join)真实实现 tools/data_join.py
# 金样本为 tmp_path 合成清洗 csv,行数/匹配率/体检值全部手算;只用合成数据(AGENTS.md 8.2)
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT, RUN
from data_join import join
from common.artifact import BusinessError, InvalidDataError

# 金样本:xk=["k1","k2"],yk=["k1"]
# X1 4 行、X2 3 行(k1=4 未匹配)→ inner join 3 行;Y 4 行(k1=5 无特征)→ left join 保 4 行
# split_col=202601:202512/202601→base(2),202602/202603→test(2);target 0/1 各 2,坏率 0.5
X1_CSV = "k1,k2,f_a\n1,10,0.5\n2,20,1.5\n3,30,2.5\n4,40,3.5\n"
X2_CSV = "k1,k2,f_b\n1,10,7\n2,20,8\n3,30,9\n"
Y_CSV = "k1,target,month\n1,0,202512\n2,1,202601\n3,0,202602\n5,1,202603\n"


def _roles(fk, cols):
    return [{"file_key": fk, "column": c, "role": r, "join_key": None, "new_name": c}
            for c, r in cols]


BASE_ROLES = (_roles("x1", [("k1", "id_number"), ("k2", "id_number"), ("f_a", "feature")])
              + _roles("x2", [("k1", "id_number"), ("k2", "id_number"), ("f_b", "feature")])
              + _roles("y", [("k1", "id_number"), ("target", "target"), ("month", "month")]))


def _setup(sandbox, envelope, x1=X1_CSV, x2=X2_CSV, y=Y_CSV, roles=None, x_names=("x1", "x2"), x3=None):
    """写清洗 csv 到 data/ + 预置上游信封,返回 cfg dict"""
    (sandbox / "runs" / RUN / "data").mkdir(parents=True, exist_ok=True)
    contents = [x1, x2] + ([x3] if x3 is not None else [])
    for fk, content in zip(x_names, contents[:len(x_names)]):
        (sandbox / "runs" / RUN / "data" / f"{RUN}_X_Cleaned{fk}.csv").write_text(content, encoding="utf-8")
    (sandbox / "runs" / RUN / "data" / f"{RUN}_Y_Cleaned.csv").write_text(y, encoding="utf-8")
    envelope("pre_join_clean", {})
    envelope("column_role_infer", {"user_confirmed": True,
                                   "column_roles": roles if roles is not None else BASE_ROLES})
    return {"data": {"data_x": [f"{fk}.csv" for fk in x_names], "data_y": "y.csv",
                     "x_join_x_keys": ["k1", "k2"], "y_join_x_keys": ["k1"],
                     "split_col": 202601, "month_col": "month", "target_col": "target", "id_cols": []}}


def test_golden_join(sandbox, envelope):
    """金样本全链路:连接明细/split/target 分布/体检/n_features 逐项手算断言"""
    cfg = _setup(sandbox, envelope)
    results, summary = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 4 and results["n_features"] == 2
    assert results["join_details"] == [
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["k1", "k2"],
         "wide_rows": 4, "wide_cols": 3},
        {"file_key": "x2", "rows": 3, "unmatched": 1, "match_rate": 0.75, "keys": ["k1", "k2"],
         "wide_rows": 3, "wide_cols": 4},
        {"file_key": "y", "rows": 4, "unmatched": 1, "match_rate": 0.75, "keys": ["k1"]}]
    assert results["target_dist"] == {"0": 2, "1": 2}
    h = results["health"]
    assert h["base_data"] == 2 and h["test_data"] == 2 and h["bad_rate"] == 0.5
    assert h["month_counts"] == {"202512": 1, "202601": 1, "202602": 1, "202603": 1}
    assert h["bad_rate_by_month"] == {"202512": 0.0, "202601": 1.0, "202602": 0.0, "202603": 1.0}
    assert summary == {"n_rows": 4, "n_features": 2, "base_data": 2, "test_data": 2}
    assert (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").exists()


def test_precheck_pending(sandbox, envelope):
    """X 间匹配率 2/4<100% → precheck_pending 报告:files(shape/keys/order)、
    x_join_steps 含基表与累积宽表 shape、y_match 实际 left join 最终 shape;不产 joined.csv"""
    cfg = _setup(sandbox, envelope, x2="k1,k2,f_b\n1,10,7\n2,20,8\n9,90,9\n")
    results, summary = join(cfg, RUN, precheck=True, force=False)
    assert results["phase"] == "precheck_pending"
    assert results["x_keys"] == ["k1", "k2"] and results["y_keys"] == ["k1"] and results["issues"] == []
    assert results["files"] == [
        {"file_key": "x1", "rows": 4, "cols": 3, "keys": ["k1", "k2"], "order": 1},
        {"file_key": "x2", "rows": 3, "cols": 3, "keys": ["k1", "k2"], "order": 2},
        {"file_key": "y", "rows": 4, "cols": 3, "keys": ["k1"], "order": 3}]
    assert results["x_join_steps"] == [
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["k1", "k2"],
         "wide_rows": 4, "wide_cols": 3},
        {"file_key": "x2", "rows": 3, "unmatched": 2, "match_rate": 0.5, "keys": ["k1", "k2"],
         "wide_rows": 2, "wide_cols": 4}]
    # Y 4 行匹配 2(k1=3,5 无特征);left join 保 4 行,列=3+4-1=6
    assert results["y_match"] == {"rows": 4, "matched": 2, "unmatched": 2, "match_rate": 0.5,
                                  "wide_rows": 4, "wide_cols": 6}
    assert summary == {"files": 3, "steps": 2}
    assert not (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").exists()


def test_precheck_all_match(sandbox, envelope):
    """预检全 100% → 仍一律 precheck_pending 不落 csv(是否正式连接由用户裁决 force)"""
    cfg = _setup(sandbox, envelope, x2="k1,k2,f_b\n1,10,7\n2,20,8\n3,30,9\n4,40,10\n")
    results, summary = join(cfg, RUN, precheck=True, force=False)
    assert results["phase"] == "precheck_pending"
    assert results["x_join_steps"][1]["match_rate"] == 1.0
    assert results["y_match"] == {"rows": 4, "matched": 3, "unmatched": 1, "match_rate": 0.75,
                                  "wide_rows": 4, "wide_cols": 6}
    assert summary == {"files": 3, "steps": 2}
    assert not (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").exists()


def test_force_skips_precheck(sandbox, envelope):
    """force=true:即使匹配率 <100% 也跳过预检正式连接"""
    cfg = _setup(sandbox, envelope, x2="k1,k2,f_b\n1,10,7\n2,20,8\n9,90,9\n")
    results, _ = join(cfg, RUN, precheck=True, force=True)
    assert results["phase"] == "joined"


def test_single_x_precheck(sandbox, envelope):
    """仅 1 个 data_X → 同样一律 precheck_pending:steps 仅基表步,Y order 末位,不产 csv"""
    cfg = _setup(sandbox, envelope, x_names=("x1",))
    results, summary = join(cfg, RUN, precheck=True, force=False)
    assert results["phase"] == "precheck_pending"
    assert results["files"] == [
        {"file_key": "x1", "rows": 4, "cols": 3, "keys": ["k1", "k2"], "order": 1},
        {"file_key": "y", "rows": 4, "cols": 3, "keys": ["k1"], "order": 2}]
    assert results["x_join_steps"] == [
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["k1", "k2"],
         "wide_rows": 4, "wide_cols": 3}]
    assert results["y_match"] == {"rows": 4, "matched": 3, "unmatched": 1, "match_rate": 0.75,
                                  "wide_rows": 4, "wide_cols": 5}
    assert summary == {"files": 2, "steps": 1}
    assert not (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").exists()


def test_yk_missing_config(sandbox, envelope):
    """y_join_x_keys 缺失 → BusinessError(退出码 2 语义)"""
    cfg = _setup(sandbox, envelope)
    cfg["data"]["y_join_x_keys"] = []
    with pytest.raises(BusinessError):
        join(cfg, RUN, precheck=False, force=False)


def test_upstream_missing(sandbox):
    """上游 pre_join_clean 信封缺失 → BusinessError"""
    cfg = {"data": {"data_x": ["x1.csv"], "data_y": "y.csv", "y_join_x_keys": ["k1"]}}
    with pytest.raises(BusinessError):
        join(cfg, RUN, precheck=False, force=False)


def test_partial_key_x_join(sandbox, envelope):
    """x 键在某 X 缺列(部分键文件)→ 按该文件可用键子集连接,合法;
    x2 仅 k1:基 x1(2 键)4 行,按 k1 inner 留 2 行,Y left 保 4 行"""
    cfg = _setup(sandbox, envelope, x2="k1,f_b\n1,7\n2,8\n")
    results, _ = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 4
    assert results["join_details"][1]["keys"] == ["k1"]
    assert results["join_details"][1]["match_rate"] == 0.5


def test_x_key_missing_in_all(sandbox, envelope):
    """x 键在全部 data_X 缺列 → InvalidDataError(退出码 4 语义)"""
    cfg = _setup(sandbox, envelope)
    cfg["data"]["x_join_x_keys"] = ["k1", "k2", "k9"]
    with pytest.raises(InvalidDataError, match="k9"):
        join(cfg, RUN, precheck=False, force=False)


def test_partial_key_three_x(sandbox, envelope):
    """3X 部分键金样本:x2 全 3 键为基(登记序第 2),x1 双键、x3 单键按登记序接入;
    每步键=交集,全程保留 3 行;Y 4 行 left 保 4,匹配 3"""
    roles = (_roles("x1", [("k1", "id_number"), ("k2", "id_number"), ("f_a", "feature")])
             + _roles("x2", [("k1", "id_number"), ("k2", "id_number"), ("k3", "id_number"), ("f_b", "feature")])
             + _roles("x3", [("k1", "id_number"), ("f_c", "feature")])
             + _roles("y", [("k1", "id_number"), ("target", "target"), ("month", "month")]))
    cfg = _setup(sandbox, envelope,
                 x2="k1,k2,k3,f_b\n1,10,100,7\n2,20,200,8\n3,30,300,9\n",
                 x3="k1,f_c\n1,0.1\n2,0.2\n3,0.3\n4,0.4\n",
                 roles=roles, x_names=("x1", "x2", "x3"))
    cfg["data"]["x_join_x_keys"] = ["k1", "k2", "k3"]
    results, summary = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 4 and results["n_features"] == 3
    assert results["join_details"] == [
        {"file_key": "x2", "rows": 3, "unmatched": 0, "match_rate": 1.0, "keys": ["k1", "k2", "k3"],
         "wide_rows": 3, "wide_cols": 4},
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["k1", "k2"],
         "wide_rows": 3, "wide_cols": 5},
        {"file_key": "x3", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["k1"],
         "wide_rows": 3, "wide_cols": 6},
        {"file_key": "y", "rows": 4, "unmatched": 1, "match_rate": 0.75, "keys": ["k1"]}]
    assert summary == {"n_rows": 4, "n_features": 3, "base_data": 2, "test_data": 2}


def test_empty_key_intersection(sandbox, envelope):
    """x2 仅 k3,与累积键集 {k1,k2} 交集为空 → InvalidDataError"""
    roles = (_roles("x1", [("k1", "id_number"), ("k2", "id_number"), ("f_a", "feature")])
             + _roles("x2", [("k3", "id_number"), ("f_b", "feature")])
             + _roles("y", [("k1", "id_number"), ("target", "target"), ("month", "month")]))
    cfg = _setup(sandbox, envelope, x2="k3,f_b\n100,7\n200,8\n", roles=roles)
    cfg["data"]["x_join_x_keys"] = ["k1", "k2", "k3"]
    with pytest.raises(InvalidDataError, match="无公共"):
        join(cfg, RUN, precheck=False, force=False)


def test_x_no_available_key(sandbox, envelope):
    """某 X 无任何可用 x 键 → InvalidDataError,无法接入"""
    cfg = _setup(sandbox, envelope, x2="f_b\n7\n8\n")
    with pytest.raises(InvalidDataError, match="无任何可用"):
        join(cfg, RUN, precheck=False, force=False)


def test_partial_key_duplicate_subset(sandbox, envelope):
    """部分键文件按其可用键子集查重复:x2 仅 k1 且 k1 重复 → InvalidDataError"""
    cfg = _setup(sandbox, envelope, x2="k1,f_b\n1,7\n1,8\n")
    with pytest.raises(InvalidDataError, match="重复"):
        join(cfg, RUN, precheck=False, force=False)


def test_y_key_union_coverage(sandbox, envelope):
    """y 键 k2 仅存在于部分 X(并集覆盖)→ 合法;合并后宽表含 k2,Y left 全匹配"""
    roles = (_roles("x1", [("k1", "id_number"), ("k2", "id_number"), ("f_a", "feature")])
             + _roles("x2", [("k1", "id_number"), ("f_b", "feature")])
             + _roles("y", [("k2", "id_number"), ("target", "target"), ("month", "month")]))
    cfg = _setup(sandbox, envelope,
                 x1="k1,k2,f_a\n1,10,0.5\n2,20,1.5\n",
                 x2="k1,f_b\n1,7\n2,8\n",
                 y="k2,target,month\n10,0,202512\n20,1,202601\n", roles=roles)
    cfg["data"]["x_join_x_keys"] = ["k1"]
    cfg["data"]["y_join_x_keys"] = ["k2"]
    results, _ = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 2
    assert results["join_details"][-1]["match_rate"] == 1.0


def test_y_key_missing_in_all_x(sandbox, envelope):
    """y 键存在于 Y 但全部 X 缺失 → 合并后宽表校验兜底 InvalidDataError"""
    roles = (_roles("x1", [("k1", "id_number"), ("f_a", "feature")])
             + _roles("x2", [("k1", "id_number"), ("f_b", "feature")])
             + _roles("y", [("k2", "id_number"), ("target", "target"), ("month", "month")]))
    cfg = _setup(sandbox, envelope,
                 x1="k1,f_a\n1,0.5\n2,1.5\n", x2="k1,f_b\n1,7\n2,8\n",
                 y="k2,target,month\n10,0,202512\n20,1,202601\n", roles=roles)
    cfg["data"]["x_join_x_keys"] = ["k1"]
    cfg["data"]["y_join_x_keys"] = ["k2"]
    with pytest.raises(InvalidDataError, match="合并后宽表"):
        join(cfg, RUN, precheck=False, force=False)


def test_y_key_missing_column(sandbox, envelope):
    """y 键在 Y 缺列 → InvalidDataError"""
    cfg = _setup(sandbox, envelope, y="target,month\n0,202512\n1,202601\n")
    with pytest.raises(InvalidDataError, match="k1"):
        join(cfg, RUN, precheck=False, force=False)


def test_xk_duplicate(sandbox, envelope):
    """X 按 xk 重复匹配 → InvalidDataError"""
    cfg = _setup(sandbox, envelope, x1=X1_CSV + "1,10,9.9\n")
    with pytest.raises(InvalidDataError, match="重复"):
        join(cfg, RUN, precheck=False, force=False)


def test_yk_duplicate_in_y(sandbox, envelope):
    """Y 按 yk 重复匹配 → InvalidDataError"""
    cfg = _setup(sandbox, envelope, y=Y_CSV + "1,0,202512\n")
    with pytest.raises(InvalidDataError, match="重复"):
        join(cfg, RUN, precheck=False, force=False)


def test_wide_yk_duplicate(sandbox, envelope):
    """xk 唯一但合并后 yk 重复(同 k1 不同 k2)→ InvalidDataError,防 left join 行数爆炸"""
    cfg = _setup(sandbox, envelope, x1="k1,k2,f_a\n1,10,0.5\n1,11,1.5\n",
                 x2="k1,k2,f_b\n1,10,7\n1,11,8\n")
    with pytest.raises(InvalidDataError, match="重复"):
        join(cfg, RUN, precheck=False, force=False)


def test_yk_swallowed_by_suffix(sandbox, envelope):
    """yk 非 xk 子集且为两 X 同名非键列 → merge 后缀吞键 → InvalidDataError"""
    roles = (_roles("x1", [("k1", "id_number"), ("k2", "id_number"), ("f_a", "feature")])
             + _roles("x2", [("k1", "id_number"), ("k2", "id_number"), ("f_b", "feature")])
             + _roles("y", [("k2", "id_number"), ("target", "target"), ("month", "month")]))
    cfg = _setup(sandbox, envelope, roles=roles,
                 y="k2,target,month\n10,0,202512\n20,1,202601\n")
    cfg["data"]["x_join_x_keys"] = ["k1"]
    cfg["data"]["y_join_x_keys"] = ["k2"]
    with pytest.raises(InvalidDataError, match="冲突后缀"):
        join(cfg, RUN, precheck=False, force=False)


@pytest.mark.parametrize("role", ["feature", "target", "month", "exclude"])
def test_forbidden_key_role(sandbox, envelope, role):
    """target/month/feature/exclude 角色列作键 → InvalidDataError,错误含列名与角色"""
    roles = _roles("x1", [("k1", role), ("k2", "id_number"), ("f_a", "feature")]) + BASE_ROLES[3:]
    cfg = _setup(sandbox, envelope, roles=roles)
    with pytest.raises(InvalidDataError, match=role):
        join(cfg, RUN, precheck=False, force=False)


def test_multi_x_no_xk(sandbox, envelope):
    """多 X 且 xk 空 → InvalidDataError,禁笛卡尔积"""
    cfg = _setup(sandbox, envelope)
    cfg["data"]["x_join_x_keys"] = []
    with pytest.raises(InvalidDataError, match="x_join_x_keys"):
        join(cfg, RUN, precheck=False, force=False)


def test_bad_target(sandbox, envelope):
    """target 非 0/1 → InvalidDataError"""
    cfg = _setup(sandbox, envelope, y="k1,target,month\n1,2,202512\n2,1,202601\n")
    with pytest.raises(InvalidDataError, match="target"):
        join(cfg, RUN, precheck=False, force=False)


def test_bad_month(sandbox, envelope):
    """month 格式非法(202513)→ InvalidDataError"""
    cfg = _setup(sandbox, envelope, y="k1,target,month\n1,0,202513\n2,1,202601\n")
    with pytest.raises(InvalidDataError, match="month"):
        join(cfg, RUN, precheck=False, force=False)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入两次连接 results/summary 逐位一致,joined.csv 字节一致"""
    cfg = _setup(sandbox, envelope)
    r1, s1 = join(cfg, RUN, precheck=False, force=False)
    first = (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").read_bytes()
    r2, s2 = join(cfg, RUN, precheck=False, force=False)
    assert r1 == r2 and s1 == s2
    assert (sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv").read_bytes() == first


def _cli(sandbox, cfg_path, *flags):
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "data_join.py"),
         "--config", cfg_path, "--run-id", RUN, *flags],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    return r.returncode, json.loads(r.stdout.strip())


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,params 记录本步 5 个入参键"""
    c = _setup(sandbox, envelope)
    code, s = _cli(sandbox, cfg(data=c["data"]))
    assert code == 0 and s["status"] == "success"
    assert s["out"] == f"runs/{RUN}/artifacts/{RUN}_data_join.json"
    assert s["summary"] == {"n_rows": 4, "n_features": 2, "base_data": 2, "test_data": 2}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "data_join" and env["tool"] == "tools/data_join.py"
    assert set(env["params"]) == {"data.x_join_x_keys", "data.y_join_x_keys",
                                  "data.split_col", "data.month_col", "data.target_col"}
    assert env["results"]["phase"] == "joined"


def test_cli_precheck_and_error(sandbox, envelope, cfg):
    """CLI --precheck 落 pending;失败(yk 缺失)exit 2 信封落 errors/ 含 hint"""
    c = _setup(sandbox, envelope, x2="k1,k2,f_b\n1,10,7\n2,20,8\n9,90,9\n")
    code, s = _cli(sandbox, cfg(data=c["data"]), "--precheck")
    assert code == 0 and s["status"] == "success"
    assert s["summary"] == {"files": 3, "steps": 2}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["results"]["phase"] == "precheck_pending"
    assert len(env["results"]["files"]) == 3 and env["results"]["y_match"]["wide_cols"] == 6
    c["data"]["y_join_x_keys"] = []
    code, s = _cli(sandbox, cfg(data=c["data"]))
    assert code == 2 and s["status"] == "error"
    assert s["out"] == f"runs/{RUN}/errors/{RUN}_data_join.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["hint"] and env["results"] == {}


def test_all_nan_and_constant_columns(sandbox, envelope):
    """AGENTS 8.1 边界:全缺失列 f_nan 与单一值列 f_const → 连接原样透传;
    Y 侧 k1=5 未匹配行 X 列全 NaN → f_const 非空值唯一=7、空值 1 处"""
    x1 = "k1,k2,f_a,f_nan,f_const\n1,10,0.5,,7\n2,20,1.5,,7\n3,30,2.5,,7\n4,40,3.5,,7\n"
    roles = BASE_ROLES + _roles("x1", [("f_nan", "feature"), ("f_const", "feature")])
    cfg = _setup(sandbox, envelope, x1=x1, roles=roles)
    results, _ = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 4 and results["n_features"] == 4
    df = pd.read_csv(sandbox / "runs" / RUN / "data" / f"{RUN}_joined.csv")
    assert df["f_nan"].isna().sum() == 4
    assert df["f_const"].isna().sum() == 1
    assert df["f_const"].dropna().unique().tolist() == [7.0]
    assert results["health"]["bad_rate"] == 0.5


def test_label_all_zero(sandbox, envelope):
    """AGENTS 8.1 边界:标签全 0(校验只查 0/1 取值,不强制两类)→ 连接成功,坏率全 0"""
    y = "k1,target,month\n1,0,202512\n2,0,202601\n3,0,202602\n5,0,202603\n"
    cfg = _setup(sandbox, envelope, y=y)
    results, _ = join(cfg, RUN, precheck=False, force=False)
    assert results["phase"] == "joined" and results["n_rows"] == 4
    assert results["target_dist"] == {"0": 4}
    h = results["health"]
    assert h["bad_rate"] == 0.0
    assert h["bad_rate_by_month"] == {"202512": 0.0, "202601": 0.0, "202602": 0.0, "202603": 0.0}