# -*- coding: utf-8 -*-
# tests/test_preprocess_fix.py — 复现测试:Bug1 路径登记缺口 / Bug2 误路由 / 多X清洗连接口径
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

RUN = "20261130_000000"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    """沙箱项目根:复制 default_config,合成 x1/x2/y 三 parquet"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    shutil.copyfile(ROOT / "config" / "default_config.json", tmp_path / "config" / "default_config.json")
    (tmp_path / "data").mkdir()
    x1 = pd.DataFrame({"cust": [1, 2, 3, 5], "f001": [1.0, -999, 3.0, 10.0],
                       "f002": [4.0, 5.0, 6.0, 7.0], "note": [-999, -999, -999, -999]})
    x2 = pd.DataFrame({"cust_no": [1, 2, 3, 4], "f003": [7.0, 8.0, 9.0, 10.0]})
    y = pd.DataFrame({"cust_no": [1, 2, 3, 4], "label": [0, 1, 0, 1],
                      "month": [202512, 202601, 202602, 202603], "score_x": [0, 0, 0, 0]})
    paths = {}
    for k, df in [("x1", x1), ("x2", x2), ("y", y)]:
        p = tmp_path / "data" / f"{k}.parquet"
        df.to_parquet(p, index=False)
        paths[k] = p
    return tmp_path, paths


def _write_peek(paths):
    from tools.common.artifact import write_artifact
    results = {}
    for k, p in paths.items():
        df = pd.read_parquet(p)
        results[k] = {"path": str(p), "columns": [{"name": c, "dtype": str(df[c].dtype)} for c in df.columns],
                      "preview": json.loads(df.head(1).to_json(orient="records"))}
    write_artifact(RUN, "data_peek", "tools/csv_peek.py", {}, "success", results=results)


def _run_cfg():
    from agents.tool_runner import ensure_run_config
    ensure_run_config(RUN)
    return json.loads(Path(f"config/runs/{RUN}.json").read_text(encoding="utf-8"))


def _save_cfg(cfg):
    Path(f"config/runs/{RUN}.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_roles():
    """column_role_infer 确认产物(改名后列名),供清洗读 feature 列"""
    from tools.common.artifact import write_artifact
    rows = [
        {"file_key": "x1", "column": "cust_no", "role": "id", "is_join_key": True},
        {"file_key": "x1", "column": "f001", "role": "feature", "is_join_key": False},
        {"file_key": "x1", "column": "f002", "role": "feature", "is_join_key": False},
        {"file_key": "x1", "column": "note", "role": "exclude", "is_join_key": False},
        {"file_key": "x2", "column": "cust_no", "role": "id", "is_join_key": True},
        {"file_key": "x2", "column": "f003", "role": "feature", "is_join_key": False},
        {"file_key": "y", "column": "cust_no", "role": "id", "is_join_key": True},
        {"file_key": "y", "column": "label", "role": "target", "is_join_key": False},
        {"file_key": "y", "column": "month", "role": "month", "is_join_key": False},
        {"file_key": "y", "column": "score_x", "role": "exclude", "is_join_key": False},
    ]
    write_artifact(RUN, "column_role_infer", "agents/preprocess_agent.py", {}, "success",
                   results={"phase": "confirmed", "column_roles": rows, "user_confirmed": True})


def _cfg_registered(paths):
    cfg = _run_cfg()
    cfg["data"]["data_x"] = [str(paths["x1"]), str(paths["x2"])]
    cfg["data"]["data_y"] = str(paths["y"])
    cfg["data"]["column_mapping"] = {"x1": {"cust": "cust_no"}}
    _save_cfg(cfg)
    _write_roles()
    return cfg


#============== Bug2:WORKFLOW 步骤误派分析 Agent ===============

def test_bug2_wrong_agent_routing(proj):
    from agents.analysis_agent import AnalysisAgent
    res = json.loads(AnalysisAgent().call({"step": "column_role_infer", "run_id": RUN}))
    assert res["status"] == "error"
    assert res["error"]["code"] == "wrong_agent"
    assert "preprocess_agent" in res["error"]["hint"]


#============== Bug1:mapping 首调登记 X/Y ===============

def test_bug1_mapping_register(proj):
    tmp, paths = proj
    _run_cfg()
    _write_peek(paths)
    from agents.preprocess_agent import PreprocessAgent
    res = json.loads(PreprocessAgent().call(
        {"step": "column_role_infer", "run_id": RUN, "phase": "mapping", "data_y": "y"}))
    assert res["status"] == "success", res
    cfg = _run_cfg()
    assert cfg["data"]["data_y"] == str(paths["y"])
    assert cfg["data"]["data_x"] == [str(paths["x1"]), str(paths["x2"])]


def test_bug1_missing_param_guide(proj):
    tmp, paths = proj
    _run_cfg()
    _write_peek(paths)
    from agents.preprocess_agent import PreprocessAgent
    res = json.loads(PreprocessAgent().call(
        {"step": "column_role_infer", "run_id": RUN, "phase": "mapping"}))
    assert res["status"] == "error"
    env = json.loads(Path(res["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "missing_param"
    assert "data_y" in env["error"]["hint"]


#============== T3:多X清洗(仅指标列+逐文件 cache) ===============

def test_clean_multix_feature_only(proj):
    tmp, paths = proj
    cfg = _cfg_registered(paths)
    from tools import data_clean
    outs, summary = data_clean.clean(cfg, RUN)
    assert (tmp / "cache" / f"{RUN}_x_clean_x1.parquet").exists()
    assert (tmp / "cache" / f"{RUN}_x_clean_x2.parquet").exists()
    assert (tmp / "cache" / f"{RUN}_y_clean.parquet").exists()
    cx1 = pd.read_parquet(tmp / "cache" / f"{RUN}_x_clean_x1.parquet")
    assert "cust_no" in cx1.columns and "cust" not in cx1.columns  # 映射改名生效
    assert pd.isna(cx1["f001"].iloc[1])  # 指标列特殊值转 nan
    assert (cx1["note"] == -999).all()  # exclude 列不转
    cy = pd.read_parquet(tmp / "cache" / f"{RUN}_y_clean.parquet")
    assert (cy["score_x"] == 0).all()  # Y 无指标列,score 规则不生效
    assert set(summary) == {"x1", "x2", "y"}


#============== T3:多X连接(Y 基表依次 inner) ===============

def test_join_multix_inner(proj):
    tmp, paths = proj
    cfg = _cfg_registered(paths)
    from tools import data_clean, data_join
    data_clean.clean(cfg, RUN)
    res, summary = data_join.join(cfg, RUN)
    assert res["n_rows"] == 3  # x1 的 cust=5 与 y 的 cust=4 互不命中,inner 后 3 行
    j1, j2 = res["joins"]
    assert j1["file_key"] == "x1" and j1["n_unmatched"] == 1 and j1["match_rate"] == 0.75
    assert j2["file_key"] == "x2" and j2["n_unmatched"] == 1 and j2["match_rate"] == 0.75
    wide = pd.read_parquet(tmp / "data" / f"{RUN}_joined.parquet")
    assert set(wide["cust_no"]) == {1, 2, 3}
    assert res["split_counts"] == {"base_data": 2, "test_data": 1}
    assert "f001" in wide.columns and "f003" in wide.columns


def test_join_conflict_same_name(proj):
    tmp, paths = proj
    x2 = pd.DataFrame({"cust_no": [1, 2, 3, 4], "f001": [7.0, 8.0, 9.0, 10.0]})
    x2.to_parquet(paths["x2"], index=False)
    cfg = _cfg_registered(paths)
    from tools import data_clean, data_join
    data_clean.clean(cfg, RUN)
    with pytest.raises(InvalidDataError, match="同名"):
        data_join.join(cfg, RUN)


def test_join_dup_key(proj):
    tmp, paths = proj
    x2 = pd.DataFrame({"cust_no": [1, 1, 3, 4], "f003": [7.0, 8.0, 9.0, 10.0]})
    x2.to_parquet(paths["x2"], index=False)
    cfg = _cfg_registered(paths)
    from tools import data_clean, data_join
    data_clean.clean(cfg, RUN)
    with pytest.raises(InvalidDataError, match="重复"):
        data_join.join(cfg, RUN)