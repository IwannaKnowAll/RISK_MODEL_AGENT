# -*- coding: utf-8 -*-
# tests/test_data_clean.py — L1 金样本:拼表前清洗(pre_join_clean)真实实现 tools/data_clean.py
# 金样本为 tmp_path 合成小 CSV,命中数/日期/月份全部手算;只用合成数据(AGENTS.md 8.2)
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT, RUN
from data_clean import clean
from common.artifact import BusinessError, InvalidDataError, write_artifact

# 金样本 X:5 行;f01 特殊值 2 处(-999/-1111),score_a 特殊值 3 处(0),note 非指标列含特殊值但不动
# ds 混合两种源格式:整型 20241031 与字符串 2024-10-31,统一转 %Y%m%d
X1_CSV = (
    "id,ds,f01,score_a,note\n"
    "1,20241031,-999,0,-999\n"
    "2,2024-10-31,5,3,0\n"
    "3,20241101,-1111,0,7\n"
    "4,20241101,8,2,-1111\n"
    "5,20241102,9,0,1\n"
)
# 金样本 Y:3 行,无 month 列,由 ds 派生 → [202410,202411,202411]
Y_CSV = (
    "id,ds,label\n"
    "1,20241031,0\n"
    "2,2024-11-01,1\n"
    "3,20241102,0\n"
)
# 指标级规则 {file_key,col,values,fill}:col=映射后列名精确匹配,fill=null 转 nan
RULES = [{"file_key": "x1", "col": "f01", "values": [-999, -1111], "fill": None},
         {"file_key": "x1", "col": "score_a", "values": [0], "fill": None}]


def _roles(fk, cols):
    """构造列角色行:cols 为 (原始列名, 角色, 新列名) 列表"""
    return [{"file_key": fk, "column": c, "role": r, "join_key": None, "new_name": n}
            for c, r, n in cols]


X1_ROLES = _roles("x1", [("id", "id_number", "id"), ("ds", "ds", "ds"),
                         ("f01", "feature", "f01"), ("score_a", "feature", "score_a"),
                         ("note", "exclude", "note")])
Y_ROLES = _roles("y", [("id", "id_number", "id"), ("ds", "ds", "ds"), ("label", "target", "label")])


def _write_csv(sandbox, name, content):
    p = sandbox / name
    p.write_text(content, encoding="utf-8")
    return str(p)


def _cfg(sandbox, **data_overrides):
    d = {"data_x": [str(sandbox / "x1.csv")], "data_y": str(sandbox / "y.csv"),
         "column_mapping": {}, "clean_rules": RULES, "ds_cols": ["ds"], "month_derive_from": "ds",
         "month_col": "month"}
    d.update(data_overrides)
    return {"data": d}


def _analysis_env(confirmed=True):
    """预置清洗前置分析信封(执行门控):最小 results,仅 user_confirmed"""
    write_artifact(RUN, "pre_join_clean", "tests/manual", params={}, status="success",
                   results={"user_confirmed": confirmed}, summary={},
                   name=f"{RUN}_analysis_pre_join_clean.json")


def _setup(sandbox, envelope, confirmed=True, roles=None, analysis_confirmed=True):
    """写金样本 CSV + 预置已确认角色信封与已确认分析信封,返回 cfg dict"""
    _write_csv(sandbox, "x1.csv", X1_CSV)
    _write_csv(sandbox, "y.csv", Y_CSV)
    envelope("column_role_infer", {"user_confirmed": confirmed,
                                   "column_roles": roles if roles is not None else X1_ROLES + Y_ROLES})
    _analysis_env(analysis_confirmed)
    return _cfg(sandbox)


def _read_out(sandbox, name, **kw):
    return pd.read_csv(sandbox / "runs" / RUN / "data" / f"{RUN}_{name}.csv", **kw)


def test_mapping_rename(sandbox, envelope):
    """列名映射:f01→f001,规则 col 用映射后列名精确匹配,命中数不变"""
    roles = _roles("x1", [("id", "id_number", "id"), ("ds", "ds", "ds"),
                          ("f01", "feature", "f001"), ("score_a", "feature", "score_a"),
                          ("note", "exclude", "note")]) + Y_ROLES
    cfg = _setup(sandbox, envelope, roles=roles)
    cfg["data"]["column_mapping"] = {"x1": {"f01": "f001"}}
    cfg["data"]["clean_rules"] = [{"file_key": "x1", "col": "f001", "values": [-999, -1111], "fill": None},
                                  {"file_key": "x1", "col": "score_a", "values": [0], "fill": None}]
    results, _ = clean(cfg, RUN)
    df = _read_out(sandbox, "X_Cleanedx1")
    assert "f001" in df.columns and "f01" not in df.columns
    assert results["files"]["x1"]["rules_hit"]["f001"] == 2
    assert df["f001"].isna().sum() == 2
    assert results["files"]["x1"]["details"][0] == {
        "action": "rename", "col": "f01", "rule": "f01 → f001", "n_rows": 5}


def test_rules_only_feature(sandbox, envelope):
    """特殊值替换仅命中指标列:f01=2、score_a=3;非指标列 note 原值不动;rules_hit 按 col 键"""
    cfg = _setup(sandbox, envelope)
    results, summary = clean(cfg, RUN)
    df = _read_out(sandbox, "X_Cleanedx1")
    assert df["f01"].isna().sum() == 2 and df["score_a"].isna().sum() == 3
    assert df["note"].tolist() == [-999, 0, 7, -1111, 1]
    assert results["files"]["x1"]["rules_hit"] == {"f01": 2, "score_a": 3}
    assert results["files"]["y"]["rules_hit"] == {}
    assert summary["special_replace"] == 5 and summary["files"] == 2


def test_details_golden(sandbox, envelope):
    """处理明细金样本:x1 无改名 → 特殊值 2 条(f01=2/score_a=3)+ds_format(5);
    y → ds_format(3)+month_derive(3);逐条与手算一致"""
    cfg = _setup(sandbox, envelope)
    results, _ = clean(cfg, RUN)
    assert results["files"]["x1"]["details"] == [
        {"action": "special_replace", "col": "f01",
         "rule": "值 [-999, -1111] → nan", "n_rows": 2},
        {"action": "special_replace", "col": "score_a",
         "rule": "值 [0] → nan", "n_rows": 3},
        {"action": "ds_format", "col": "ds", "rule": "日期 → %Y%m%d", "n_rows": 5}]
    assert results["files"]["y"]["details"] == [
        {"action": "ds_format", "col": "ds", "rule": "日期 → %Y%m%d", "n_rows": 3},
        {"action": "month_derive", "col": "month", "rule": "ds → %Y%m 整型", "n_rows": 3}]


def test_ds_both_formats(sandbox, envelope):
    """ds 两种源格式(20241031/2024-10-31)统一转 %Y%m%d 字符串"""
    cfg = _setup(sandbox, envelope)
    results, _ = clean(cfg, RUN)
    df = _read_out(sandbox, "X_Cleanedx1", dtype={"ds": str})
    assert df["ds"].tolist() == ["20241031", "20241031", "20241101", "20241101", "20241102"]
    assert results["files"]["x1"]["ds_converted"] == ["ds"]


def test_month_derive(sandbox, envelope):
    """Y 无 month 列:由 ds 派生 %Y%m 整型,手算 [202410,202411,202411]"""
    cfg = _setup(sandbox, envelope)
    results, _ = clean(cfg, RUN)
    df = _read_out(sandbox, "Y_Cleaned")
    assert df["month"].tolist() == [202410, 202411, 202411]
    assert pd.api.types.is_integer_dtype(df["month"])
    assert results["files"]["y"]["month_derived"] == {"from": "ds", "n_rows": 3}


def test_month_source_null(sandbox, envelope):
    """月份派生源列含空值 → InvalidDataError(退出码 4 语义)"""
    cfg = _setup(sandbox, envelope)
    _write_csv(sandbox, "y.csv", "id,ds,label\n1,20241031,0\n2,,1\n")
    with pytest.raises(InvalidDataError):
        clean(cfg, RUN)


def test_month_source_missing(sandbox, envelope):
    """月份派生源列缺失 → InvalidDataError"""
    cfg = _setup(sandbox, envelope)
    cfg["data"]["month_derive_from"] = "nope"
    with pytest.raises(InvalidDataError):
        clean(cfg, RUN)


def test_roles_unconfirmed(sandbox, envelope):
    """角色信封 user_confirmed=false → BusinessError(退出码 2 语义)"""
    cfg = _setup(sandbox, envelope, confirmed=False)
    with pytest.raises(BusinessError):
        clean(cfg, RUN)


def test_roles_envelope_missing(sandbox):
    """角色信封缺失 → BusinessError"""
    _write_csv(sandbox, "x1.csv", X1_CSV)
    _write_csv(sandbox, "y.csv", Y_CSV)
    with pytest.raises(BusinessError):
        clean(_cfg(sandbox), RUN)


def test_analysis_envelope_missing(sandbox, envelope):
    """执行门控:角色已确认但清洗前置分析信封缺失 → BusinessError"""
    _write_csv(sandbox, "x1.csv", X1_CSV)
    _write_csv(sandbox, "y.csv", Y_CSV)
    envelope("column_role_infer", {"user_confirmed": True, "column_roles": X1_ROLES + Y_ROLES})
    with pytest.raises(BusinessError, match="分析信封缺失"):
        clean(_cfg(sandbox), RUN)


def test_analysis_unconfirmed(sandbox, envelope):
    """执行门控:分析信封 user_confirmed=false → BusinessError"""
    cfg = _setup(sandbox, envelope, analysis_confirmed=False)
    with pytest.raises(BusinessError, match="未确认"):
        clean(cfg, RUN)


def test_multi_x(sandbox, envelope):
    """多 X 文件逐文件产出清洗 csv,摘要按 file_key 分组"""
    x2_roles = _roles("x2", [("id", "id_number", "id"), ("ds", "ds", "ds"), ("f02", "feature", "f02")])
    cfg = _setup(sandbox, envelope, roles=X1_ROLES + x2_roles + Y_ROLES)
    p2 = _write_csv(sandbox, "x2.csv", "id,ds,f02\n1,20241031,-999\n2,20241101,6\n")
    cfg["data"]["data_x"].append(p2)
    cfg["data"]["clean_rules"] = RULES + [{"file_key": "x2", "col": "f02", "values": [-999], "fill": None}]
    results, summary = clean(cfg, RUN)
    assert set(results["files"]) == {"x1", "x2", "y"} and summary["files"] == 3
    assert results["files"]["x2"]["rules_hit"] == {"f02": 1}
    assert (sandbox / "runs" / RUN / "data" / f"{RUN}_X_Cleanedx2.csv").exists()
    assert summary["special_replace"] == 6


def test_no_derive_when_null(sandbox, envelope):
    """month_derive_from=null:不派生,Y 自带 month 列原样保留"""
    cfg = _setup(sandbox, envelope)
    _write_csv(sandbox, "y.csv", "id,ds,month,label\n1,20241031,202410,0\n2,20241101,202411,1\n")
    cfg["data"]["month_derive_from"] = None
    results, _ = clean(cfg, RUN)
    df = _read_out(sandbox, "Y_Cleaned")
    assert df["month"].tolist() == [202410, 202411]
    assert results["files"]["y"]["month_derived"] is None


def test_bad_date_value(sandbox, envelope):
    """ds 列含无法解析值 → InvalidDataError,错误信息含列名"""
    cfg = _setup(sandbox, envelope)
    _write_csv(sandbox, "x1.csv", "id,ds,f01,score_a,note\n1,abc,1,1,1\n")
    with pytest.raises(InvalidDataError, match="ds"):
        clean(cfg, RUN)


def test_idempotent_rerun(sandbox, envelope):
    """重跑幂等:同输入两次清洗 results/summary 逐位一致,清洗 csv 字节一致"""
    cfg = _setup(sandbox, envelope)
    r1, s1 = clean(cfg, RUN)
    x_first = (sandbox / "runs" / RUN / "data" / f"{RUN}_X_Cleanedx1.csv").read_bytes()
    y_first = (sandbox / "runs" / RUN / "data" / f"{RUN}_Y_Cleaned.csv").read_bytes()
    r2, s2 = clean(cfg, RUN)
    assert r1 == r2 and s1 == s2
    assert (sandbox / "runs" / RUN / "data" / f"{RUN}_X_Cleanedx1.csv").read_bytes() == x_first
    assert (sandbox / "runs" / RUN / "data" / f"{RUN}_Y_Cleaned.csv").read_bytes() == y_first


def _cli(sandbox, cfg_path):
    """CLI 直调真实脚本,cwd=沙箱,返回 (退出码, stdout 单行 JSON)"""
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "data_clean.py"),
         "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    return r.returncode, json.loads(r.stdout.strip())


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 schema 齐全,params 记录本步 7 个入参键"""
    c = _setup(sandbox, envelope)
    code, s = _cli(sandbox, cfg(data=c["data"]))
    assert code == 0 and s["status"] == "success"
    assert s["out"] == f"runs/{RUN}/artifacts/{RUN}_pre_join_clean.json"
    assert s["summary"] == {"files": 2, "special_replace": 5}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["run_id"] == RUN and env["step"] == "pre_join_clean" and env["tool"] == "tools/data_clean.py"
    assert set(env["params"]) == {"data.data_x", "data.data_y", "data.column_mapping",
                                  "data.clean_rules", "data.ds_cols", "data.month_derive_from", "data.month_col"}
    assert env["results"]["files"]["y"]["month_derived"] == {"from": "ds", "n_rows": 3}


def test_cli_error_envelope(sandbox, envelope, cfg):
    """CLI 失败:角色未确认 exit 2,失败信封落 errors/ 且含 error.hint"""
    c = _setup(sandbox, envelope, confirmed=False)
    code, s = _cli(sandbox, cfg(data=c["data"]))
    assert code == 2 and s["status"] == "error"
    assert s["out"] == f"runs/{RUN}/errors/{RUN}_pre_join_clean.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["hint"] and env["results"] == {}


def test_all_nan_and_constant_passthrough(sandbox, envelope):
    """AGENTS 8.1 边界:全缺失列 f_nan 与单一值列 f_const(无对应规则)→ 原样透传,
    命中数不变,special_replace 总数不变"""
    roles = X1_ROLES + _roles("x1", [("f_nan", "feature", "f_nan"),
                                     ("f_const", "feature", "f_const")]) + Y_ROLES
    cfg = _setup(sandbox, envelope, roles=roles)
    lines = X1_CSV.splitlines()
    wide = lines[0] + ",f_nan,f_const\n" + "\n".join(ln + ",,5" for ln in lines[1:]) + "\n"
    _write_csv(sandbox, "x1.csv", wide)
    results, summary = clean(cfg, RUN)
    df = _read_out(sandbox, "X_Cleanedx1")
    assert df["f_nan"].isna().all()
    assert df["f_const"].tolist() == [5] * 5
    assert results["files"]["x1"]["rules_hit"] == {"f01": 2, "score_a": 3}
    assert summary["special_replace"] == 5