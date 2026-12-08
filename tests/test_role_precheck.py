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