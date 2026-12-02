# -*- coding: utf-8 -*-
# tests/test_ds_int_date.py — 复现测试:ds 整型 %Y%m%d 日期被 pd.to_datetime 当 epoch 纳秒解析,
# 20260225 静默变 '19700101',连锁导致 month 派生全 197001、y 键退化重复 → data_join invalid_data
# 沙箱合成数据:tmp_path + monkeypatch.chdir,不触碰真实数据与主分支产物
import json
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from common.artifact import InvalidDataError  # noqa: E402  tools/ 侧协议异常

RUN = "20261202_000000"


def _sandbox(tmp_path, monkeypatch, ds_values):
    """沙箱项目根:最小 x/y 两 parquet + run config + column_role_infer 确认信封"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config" / "runs").mkdir(parents=True)
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    x = pd.DataFrame({"id_number": ["a", "b"], "f001": [1.0, 2.0]})
    y = pd.DataFrame({"ds": ds_values, "label": [0, 1]})
    (tmp_path / "data").mkdir()
    x.to_parquet(tmp_path / "data" / "x.parquet", index=False)
    y.to_parquet(tmp_path / "data" / "y.parquet", index=False)
    cfg["data"]["data_x"] = ["data/x.parquet"]
    cfg["data"]["data_y"] = "data/y.parquet"
    cfg["data"]["column_mapping"] = {}
    cfg["data"]["clean_rules"] = []
    cfg["data"]["ds_cols"] = ["ds"]
    cfg["data"]["month_derive_from"] = "ds"
    (tmp_path / "config" / "runs" / f"{RUN}.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    from tools.common.artifact import write_artifact
    rows = [
        {"file_key": "x", "column": "id_number", "role": "test_id", "join_key": "x_join_x+y_join_x", "new_name": "id_number"},
        {"file_key": "x", "column": "f001", "role": "feature", "join_key": "not_key", "new_name": "f001"},
        {"file_key": "y", "column": "ds", "role": "ds", "join_key": "y_join_x", "new_name": "ds"},
        {"file_key": "y", "column": "label", "role": "target", "join_key": "not_key", "new_name": "label"},
    ]
    write_artifact(RUN, "column_role_infer", "agents/preprocess_agent.py", {}, "success",
                   results={"phase": "confirmed", "column_roles": rows, "user_confirmed": True})
    return tmp_path, cfg


@pytest.mark.parametrize("ds_values", [
    [20260225, 20260315],            # 整型 %Y%m%d(CSV 读入常见形态,bug 主场景)
    ["20260225", "20260315"],        # 8 位数字串
    ["2026-02-25", "2026-03-15"],    # ISO 字符串(原逻辑回归保护)
])
def test_ds_int_date_parsed(tmp_path, monkeypatch, ds_values):
    tmp, cfg = _sandbox(tmp_path, monkeypatch, ds_values)
    from tools import data_clean
    data_clean.clean(cfg, RUN)
    cy = pd.read_parquet(tmp / "cache" / f"{RUN}_y_clean.parquet")
    assert cy["ds"].tolist() == ["20260225", "20260315"]  # 当前 bug:整型/数字串输出 '19700101'
    assert cy["month"].tolist() == [202602, 202603]       # 当前 bug:全 197001


def test_ds_invalid_value_raises(tmp_path, monkeypatch):
    tmp, cfg = _sandbox(tmp_path, monkeypatch, ["20260225", "abc"])
    from tools import data_clean
    with pytest.raises(InvalidDataError, match="无法解析"):
        data_clean.clean(cfg, RUN)


def test_ds_invalid_eight_digit_raises(tmp_path, monkeypatch):
    tmp, cfg = _sandbox(tmp_path, monkeypatch, [20260225, 20261345])  # 8 位但非法月份
    from tools import data_clean
    with pytest.raises(InvalidDataError, match="无法解析"):
        data_clean.clean(cfg, RUN)