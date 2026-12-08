# -*- coding: utf-8 -*-
# tools/role_precheck.py 单元测试:拼表前预检(确认卡临时查询,不落库)
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from role_precheck import precheck


def test_y_row_x_join_x_issue(tmp_path):
    """B2:data_y 行标 x_join_x → issue 拦截(标签表不参与 X 间连接键)"""
    yp = tmp_path / "synth_Y.csv"
    yp.write_text("test_id,label\n1,0\n", encoding="utf-8")
    cfg = {"data": {"data_x": [], "data_y": str(yp)}}
    rows = [{"file_key": "synth_Y", "column": "test_id", "role": "test_id",
             "join_key": "x_join_x+y_join_x", "new_name": "test_id"},
            {"file_key": "synth_Y", "column": "label", "role": "target",
             "join_key": "not_key", "new_name": "label"}]
    res = precheck(cfg, rows)
    assert any("data_y" in i["message"] and "x_join_x" in i["message"] for i in res["issues"])
    assert res["x_join_steps"] == [] and res["y_match"] is None


#============== B4 预检报告:files 清单 / steps 含基表与宽表 shape / Y left join 最终 shape ===============

X1_CSV = "uid,dt,f_a\n1,202601,0.5\n2,202601,1.5\n3,202602,2.5\n4,202602,3.5\n"
X2_CSV = "uid,dt,f_b\n1,202601,7\n2,202601,8\n9,202602,9\n"
Y_CSV = "uid,label,month\n1,0,202601\n2,1,202601\n3,0,202602\n5,1,202602\n"


def _row(fk, col, role, jk, new=None):
    return {"file_key": fk, "column": col, "role": role, "join_key": jk, "new_name": new or col}


def _rows(with_x2=True):
    """键列改名 uid→ID_COL / dt→DS_COL;xk=[ID_COL,DS_COL],yk=[ID_COL]"""
    rows = [_row("x1", "uid", "id_number", "x_join_x+y_join_x", "ID_COL"),
            _row("x1", "dt", "ds", "x_join_x", "DS_COL"),
            _row("x1", "f_a", "feature", "not_key")]
    if with_x2:
        rows += [_row("x2", "uid", "id_number", "x_join_x+y_join_x", "ID_COL"),
                 _row("x2", "dt", "ds", "x_join_x", "DS_COL"),
                 _row("x2", "f_b", "feature", "not_key")]
    rows += [_row("y", "uid", "id_number", "y_join_x", "ID_COL"),
             _row("y", "label", "target", "not_key"),
             _row("y", "month", "month", "not_key")]
    return rows


def _setup(tmp_path, with_x2=True, y_csv=Y_CSV):
    (tmp_path / "x1.csv").write_text(X1_CSV, encoding="utf-8")
    xs = [str(tmp_path / "x1.csv")]
    if with_x2:
        (tmp_path / "x2.csv").write_text(X2_CSV, encoding="utf-8")
        xs.append(str(tmp_path / "x2.csv"))
    (tmp_path / "y.csv").write_text(y_csv, encoding="utf-8")
    return {"data": {"data_x": xs, "data_y": str(tmp_path / "y.csv")}}


def test_report_files_steps_y_match(tmp_path):
    """2X+Y 金样本:files(shape/可用键/连接序)、steps 含基表与累积宽表 shape、
    y_match 实际 left join 最终 shape(4 行 6 列);x2 匹配 2/4"""
    res = precheck(_setup(tmp_path), _rows())
    assert res["issues"] == [] and res["x_keys"] == ["ID_COL", "DS_COL"] and res["y_keys"] == ["ID_COL"]
    assert res["files"] == [
        {"file_key": "x1", "rows": 4, "cols": 3, "keys": ["ID_COL", "DS_COL"], "order": 1},
        {"file_key": "x2", "rows": 3, "cols": 3, "keys": ["ID_COL", "DS_COL"], "order": 2},
        {"file_key": "y", "rows": 4, "cols": 3, "keys": ["ID_COL"], "order": 3}]
    assert res["x_join_steps"] == [
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["ID_COL", "DS_COL"],
         "wide_rows": 4, "wide_cols": 3},
        {"file_key": "x2", "rows": 3, "unmatched": 2, "match_rate": 0.5, "keys": ["ID_COL", "DS_COL"],
         "wide_rows": 2, "wide_cols": 4}]
    assert res["y_match"] == {"rows": 4, "matched": 2, "unmatched": 2, "match_rate": 0.5,
                              "wide_rows": 4, "wide_cols": 6}


def test_single_x_report(tmp_path):
    """单 X 预检:steps 仅基表步,Y order 末位,y_match 匹配 3/4、最终 4 行 5 列"""
    res = precheck(_setup(tmp_path, with_x2=False), _rows(with_x2=False))
    assert res["issues"] == []
    assert res["files"] == [
        {"file_key": "x1", "rows": 4, "cols": 3, "keys": ["ID_COL", "DS_COL"], "order": 1},
        {"file_key": "y", "rows": 4, "cols": 3, "keys": ["ID_COL"], "order": 2}]
    assert res["x_join_steps"] == [
        {"file_key": "x1", "rows": 4, "unmatched": 0, "match_rate": 1.0, "keys": ["ID_COL", "DS_COL"],
         "wide_rows": 4, "wide_cols": 3}]
    assert res["y_match"] == {"rows": 4, "matched": 3, "unmatched": 1, "match_rate": 0.75,
                              "wide_rows": 4, "wide_cols": 5}


def test_y_conflict_suffix_wide_cols(tmp_path):
    """Y 与宽表同名非键列 f_a 冲突 → left join 后缀成 f_a_x/f_a_y 两列,
    最终 shape 出自实际 merge(2 行 5 列;按列名去重并集推会错得 4 列),禁算术推"""
    res = precheck(_setup(tmp_path, with_x2=False, y_csv="uid,label,f_a\n1,0,9\n2,1,9\n"),
                   _rows(with_x2=False))
    assert res["issues"] == []
    assert res["y_match"] == {"rows": 2, "matched": 2, "unmatched": 0, "match_rate": 1.0,
                              "wide_rows": 2, "wide_cols": 5}


def test_early_return_files_order_none(tmp_path):
    """早退路径(y 键缺失 issue):files 含已读文件且 order=None,steps/y_match 空"""
    res = precheck(_setup(tmp_path, with_x2=False, y_csv="label,month\n0,202601\n1,202602\n"),
                   _rows(with_x2=False))
    assert any("在 data_Y 缺失" in i["message"] for i in res["issues"])
    assert res["files"] == [
        {"file_key": "x1", "rows": 4, "cols": 3, "keys": ["ID_COL", "DS_COL"], "order": None},
        {"file_key": "y", "rows": 2, "cols": 2, "keys": [], "order": None}]
    assert res["x_join_steps"] == [] and res["y_match"] is None