# -*- coding: utf-8 -*-
# tests/test_server.py — webui server 层单测(沙箱:server.ROOT 与 cwd 均指向临时目录,仓库零污染)
import json
import shutil
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    """沙箱 client:runs/ 与全局 config 全落临时目录;default_config 复制入沙箱"""
    (tmp_path / "runs").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    shutil.copyfile(ROOT / "config" / "default_config.json", tmp_path / "config" / "default_config.json")
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    server._sessions.clear()  # 防跨用例 run_id 秒级碰撞复用旧会话(step_params/pending 串味)
    with TestClient(server.app) as c:
        yield c
    server._sessions.clear()


def test_new_run_visible_before_first_envelope(client):
    """重现:起 run 后、首轮对话(信封落库)前,run 列表必须已含该 run_id。
    根因:_scan_run_ids 只扫 artifacts/errors 信封,新 run 仅有 run 级 config → 列表缺失"""
    rid = client.post("/api/runs").json()["run_id"]
    runs = client.get("/api/runs").json()["runs"]
    assert rid in [r["run_id"] for r in runs], "新起 run 未出现在 /api/runs(信封落库前)"


#============== T5:confirm/retry 端点 ===============

def _mk_env(tmp_path, run_id, step, results=None, status="success"):
    """落最小合法信封:success→runs/{run_id}/artifacts/,非 success→runs/{run_id}/errors/(含 error 三要素)"""
    d = tmp_path / "runs" / run_id / ("artifacts" if status == "success" else "errors")
    d.mkdir(parents=True, exist_ok=True)
    env = {"run_id": run_id, "step": step, "tool": "t", "timestamp": "2026-12-07T00:00:00+08:00",
           "params": {}, "status": status, "results": results or {}, "summary": {}}
    if status != "success":
        env["results"] = {}
        env["error"] = {"code": "business_error", "message": "m", "hint": "h"}
    (d / f"{run_id}_{step}.json").write_text(json.dumps(env, ensure_ascii=False), encoding="utf-8")
    return env


def _prefix(tmp_path, run_id, last_step):
    """落 last_step 之前(不含)全部步骤 success 信封;决策步 user_confirmed=true;
    仅 last_step 在初筛之后时 stat_wide_merge 带 waterfall(初筛完成判定)并补初筛 analysis 确认信封;
    在终筛之后时补终筛 analysis 确认信封"""
    steps = [s["step"] for s in server.WORKFLOW]
    idx = steps.index(last_step)
    fst_idx = steps.index("fst_var_select")
    final_idx = steps.index("final_var_select")
    for s in server.WORKFLOW[:idx]:
        res = {}
        if s["decision"] and s["step"] != "fst_var_select":
            res["user_confirmed"] = True
        if s["step"] == "stat_wide_merge" and idx > fst_idx:
            res["waterfall"] = []
        if s["step"] == "data_join":
            res["phase"] = "joined"  # data_join 完成特判:phase=joined 才算完成
        _mk_env(tmp_path, run_id, s["step"], res)
    if idx > fst_idx:
        _mk_env(tmp_path, run_id, "analysis_fst_var_select", {"user_confirmed": True})
    if idx > final_idx:
        _mk_env(tmp_path, run_id, "analysis_final_var_select", {"user_confirmed": True})


@pytest.fixture
def stub_advance(monkeypatch):
    """advance 桩:避免真实执行;记录调用供断言(flags/reruns 逐次记录 dispatch_approved/rerun_step)"""
    class _Calls(list):
        def __init__(self):
            super().__init__()
            self.flags = []
            self.reruns = []

    calls = _Calls()

    def fake(run_id, config=None, step_params=None, on_event=None, required_params=None,
             dispatch_approved=False, rerun_step=None):
        calls.append(run_id)
        calls.flags.append(dispatch_approved)
        calls.reruns.append(rerun_step)
        return {"state": "done", "executed": []}

    monkeypatch.setattr(server, "advance", fake)
    return calls


def _wait_bg(run_id):
    """阻塞获取 run 锁即后台推进线程已结束(端点持锁,线程 finally 释放)"""
    sess = server._get_session(run_id)
    with sess.lock:
        pass


def _role_rows():
    return [{"file_key": "data_x_1", "column": "f0", "role": "feature", "join_key": "not_key",
             "new_name": "f0", "suspect": True, "basis": "命中指标字典", "source": "inferred"},
            {"file_key": "data_x_1", "column": "phone_no", "role": "mobile", "join_key": "not_key",
             "new_name": "MOBILE_COL", "suspect": False, "basis": "LLM 语义推断", "source": "inferred"}]


def _pause_role(tmp_path, rid):
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": _role_rows(), "user_confirmed": False})


def _dec_roles():
    return {"column_roles": [
        {"file_key": "data_x_1", "column": "f0", "role": "exclude", "join_key": "not_key", "new_name": "f0"},
        {"file_key": "data_x_1", "column": "phone_no", "role": "mobile", "join_key": "not_key", "new_name": "MOBILE_COL"}]}


def test_confirm_rejected_when_not_paused(client, stub_advance):
    """门控:locate_next=pending(无信封)时确认 → 409 禁抢跑"""
    rid = client.post("/api/runs").json()["run_id"]
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "column_role_infer", "decisions": _dec_roles()})
    assert resp.status_code == 409
    assert not stub_advance


def test_confirm_rejected_step_mismatch(client, tmp_path, stub_advance):
    """门控:paused 步与提交 step 不匹配 → 409"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "final_var_select", "decisions": {}})
    assert resp.status_code == 409


def test_confirm_invalid_enum_400(client, tmp_path, stub_advance):
    """schema 校验:非法 role 枚举 → 400 invalid_param,信封不写回"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid)
    dec = _dec_roles()
    dec["column_roles"][0]["role"] = "not_a_role"
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 400 and "invalid_param" in resp.json()["detail"]
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_column_role_infer.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is False


def test_confirm_missing_field_400(client, tmp_path, stub_advance):
    """schema 校验:行缺 join_key 字段 → 400,禁代填"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid)
    dec = _dec_roles()
    del dec["column_roles"][0]["join_key"]
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 400


def test_confirm_y_row_x_join_x_400(client, tmp_path, stub_advance):
    """B2:data_y 行 join_key 含 x_join_x → 400(标签表不参与 X 间连接)"""
    rid = client.post("/api/runs").json()["run_id"]
    cfg_path = tmp_path / "runs" / rid / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["data"]["data_y"] = "data/synth_Y.csv"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rows = _role_rows() + [{"file_key": "synth_Y", "column": "test_id", "role": "test_id",
                            "join_key": "y_join_x", "new_name": "test_id",
                            "suspect": False, "basis": "规范名", "source": "inferred"}]
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": rows, "user_confirmed": False})
    dec = {"column_roles": [
        {"file_key": r["file_key"], "column": r["column"], "role": r["role"],
         "join_key": r["join_key"], "new_name": r["new_name"]} for r in rows]}
    dec["column_roles"][-1]["join_key"] = "x_join_x+y_join_x"
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 400 and "x_join_x" in resp.json()["detail"]
    assert not stub_advance


def test_column_role_confirm_writeback(client, tmp_path, stub_advance):
    """写回:改动行 source=user_modified、保留 suspect/basis;未改行 source 不变;
    phase=confirmed、user_confirmed=true;config column_mapping 按 new_name≠原始列名生成;
    写回后后台 advance 被触发"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": _dec_roles()})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_column_role_infer.json").read_text(encoding="utf-8"))
    res = env["results"]
    assert res["phase"] == "confirmed" and res["user_confirmed"] is True
    r0, r1 = res["column_roles"]
    assert r0["role"] == "exclude" and r0["source"] == "user_modified"
    assert r0["suspect"] is True and r0["basis"] == "命中指标字典"
    assert r1["source"] == "inferred"  # 未改动行不改标
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["data"]["column_mapping"] == {"data_x_1": {"phone_no": "MOBILE_COL"}}
    assert stub_advance == [rid]


def test_confirm_locked_name_and_col_keys_writeback(client, tmp_path, stub_advance):
    """B3:锁定角色新列名强制 {ROLE}_COL 大写(用户传任意值无效);
    确认写回 target_col/month_col/ds_cols,month_derive_from 按 mapping 重映射"""
    rid = client.post("/api/runs").json()["run_id"]
    cfg_path = tmp_path / "runs" / rid / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["data"]["data_y"] = "data/synth_Y.csv"
    cfg["data"]["month_derive_from"] = "ds"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rows = _role_rows() + [
        {"file_key": "synth_Y", "column": "label", "role": "target", "join_key": "not_key",
         "new_name": "label", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "synth_Y", "column": "month", "role": "month", "join_key": "not_key",
         "new_name": "month", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "synth_Y", "column": "ds", "role": "ds", "join_key": "y_join_x",
         "new_name": "ds", "suspect": False, "basis": "b", "source": "inferred"}]
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": rows, "user_confirmed": False})
    dec = {"column_roles": [{k: r[k] for k in ("file_key", "column", "role", "join_key", "new_name")}
                            for r in rows]}
    dec["column_roles"][1]["new_name"] = "whatever"  # mobile 行传任意值,应被锁定覆盖
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_column_role_infer.json").read_text(encoding="utf-8"))
    names = {(r["file_key"], r["column"]): r["new_name"] for r in env["results"]["column_roles"]}
    assert names[("data_x_1", "phone_no")] == "MOBILE_COL"
    assert names[("synth_Y", "label")] == "TARGET_COL"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["data"]["target_col"] == "TARGET_COL"
    assert cfg["data"]["month_col"] == "MONTH_COL"
    assert cfg["data"]["ds_cols"] == ["DS_COL"]
    assert cfg["data"]["month_derive_from"] == "DS_COL"


def test_confirm_month_derive_writeback_when_y_no_month(client, tmp_path, stub_advance):
    """重现:Y 无 month 角色且恰一条 ds 行时,确认须写回 month_derive_from=该行新列名,
    供拼表前清洗(pre_join_clean)派生月份;根因:_confirm_column_role_infer 仅对非空重映射、
    null 不写 → 清洗不派生 month → 宽表连接(data_join)报缺少月份列"""
    rid = client.post("/api/runs").json()["run_id"]
    cfg_path = tmp_path / "runs" / rid / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["data"]["data_y"] = "data/synth_Y.csv"
    cfg["data"]["month_derive_from"] = None
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rows = _role_rows() + [
        {"file_key": "synth_Y", "column": "label", "role": "target", "join_key": "not_key",
         "new_name": "label", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "synth_Y", "column": "ds", "role": "ds", "join_key": "y_join_x",
         "new_name": "ds", "suspect": False, "basis": "b", "source": "inferred"}]
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": rows, "user_confirmed": False})
    dec = {"column_roles": [{k: r[k] for k in ("file_key", "column", "role", "join_key", "new_name")}
                            for r in rows]}
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 200
    _wait_bg(rid)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["data"]["month_derive_from"] == "DS_COL", "Y 无 month 角色且唯一 ds 行:确认未写回 month_derive_from"


def test_confirm_month_derive_not_written_when_y_has_month(client, tmp_path, stub_advance):
    """Y 自带 month 角色时月份以该列为唯一来源,确认不写 month_derive_from(保持 null)"""
    rid = client.post("/api/runs").json()["run_id"]
    cfg_path = tmp_path / "runs" / rid / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["data"]["data_y"] = "data/synth_Y.csv"
    cfg["data"]["month_derive_from"] = None
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rows = _role_rows() + [
        {"file_key": "synth_Y", "column": "label", "role": "target", "join_key": "not_key",
         "new_name": "label", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "synth_Y", "column": "month", "role": "month", "join_key": "not_key",
         "new_name": "month", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "synth_Y", "column": "ds", "role": "ds", "join_key": "y_join_x",
         "new_name": "ds", "suspect": False, "basis": "b", "source": "inferred"}]
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": rows, "user_confirmed": False})
    dec = {"column_roles": [{k: r[k] for k in ("file_key", "column", "role", "join_key", "new_name")}
                            for r in rows]}
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 200
    _wait_bg(rid)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["data"]["month_derive_from"] is None


def test_confirm_mapping_feeds_clean(client, tmp_path, stub_advance):
    """重现:confirm 写回 column_mapping 须为嵌套 {file_key:{列:新名}}(data_clean.clean 读取格式),
    否则拼表前清洗改名不生效 → 清洗 csv 仍原始列名 → 宽表连接(data_join)连接键缺失"""
    import pandas as pd
    from tools.data_clean import clean
    rid = client.post("/api/runs").json()["run_id"]
    xp, yp = tmp_path / "u_x.csv", tmp_path / "u_y.csv"
    xp.write_text("user_id,f1\n1,0.5\n2,0.7\n", encoding="utf-8")
    yp.write_text("user_id,label\n1,0\n2,1\n", encoding="utf-8")
    cfg_path = tmp_path / "runs" / rid / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["data"]["data_x"] = [str(xp)]
    cfg["data"]["data_y"] = str(yp)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    _mk_env(tmp_path, rid, "data_peek")
    rows = [
        {"file_key": "u_x", "column": "user_id", "role": "test_id", "join_key": "x_join_x+y_join_x",
         "new_name": "test_id", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "u_x", "column": "f1", "role": "feature", "join_key": "not_key",
         "new_name": "f1", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "u_y", "column": "user_id", "role": "test_id", "join_key": "y_join_x",
         "new_name": "test_id", "suspect": False, "basis": "b", "source": "inferred"},
        {"file_key": "u_y", "column": "label", "role": "target", "join_key": "not_key",
         "new_name": "label", "suspect": False, "basis": "b", "source": "inferred"},
    ]
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "roles_pending", "column_roles": rows, "user_confirmed": False})
    dec = {"column_roles": [{k: r[k] for k in ("file_key", "column", "role", "join_key", "new_name")}
                            for r in rows]}
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "column_role_infer", "decisions": dec})
    assert resp.status_code == 200
    _wait_bg(rid)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    # 预置已确认清洗前置分析信封(清洗执行门控;T4 起由确认卡写回)
    _mk_env(tmp_path, rid, "analysis_pre_join_clean", {"user_confirmed": True})
    clean(cfg, rid)
    header = pd.read_csv(tmp_path / "runs" / rid / "data" / f"{rid}_X_Cleanedu_x.csv", nrows=0).columns.tolist()
    assert "TEST_ID_COL" in header, "清洗 csv 未改名:confirm 写回 column_mapping 格式与 data_clean 期望不符"


def test_fst_confirm_writeback(client, tmp_path, stub_advance):
    """初筛门前置特例:写回 analysis_fst_var_select 信封 user_confirmed=true,
    config screen_rules 整体替换;stat_wide_merge 信封不动"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "fst_var_select")
    _mk_env(tmp_path, rid, "analysis_fst_var_select",
            {"quantile_overview": [], "sensitivity": [], "presets": [], "user_confirmed": False})
    rules = [{"stat": "iv_total", "op": ">=", "value": 0.05, "level": "exclude"}]
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "fst_var_select", "decisions": {"screen_rules": rules}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_fst_var_select.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is True
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["screen_rules"] == rules
    assert stub_advance == [rid]


def test_fst_confirm_invalid_op_400(client, tmp_path, stub_advance):
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "fst_var_select")
    _mk_env(tmp_path, rid, "analysis_fst_var_select", {"user_confirmed": False})
    rules = [{"stat": "iv_total", "op": "!=", "value": 0.05, "level": "exclude"}]
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "fst_var_select", "decisions": {"screen_rules": rules}})
    assert resp.status_code == 400


def _clean_rows():
    return [{"file_key": "data_x_1", "col": "f0", "values": [-999, -1111], "fill": None},
            {"file_key": "data_x_1", "col": "f1", "values": [], "fill": None}]


def _pause_clean(tmp_path, rid, with_analysis=True):
    """清洗确认暂停态:角色确认信封含两 feature 列(f0/f1),分析信封未确认"""
    _mk_env(tmp_path, rid, "data_peek")
    _mk_env(tmp_path, rid, "column_role_infer",
            {"phase": "confirmed", "user_confirmed": True, "column_roles": [
                {"file_key": "data_x_1", "column": c, "role": "feature", "join_key": "not_key", "new_name": c}
                for c in ("f0", "f1")]})
    if with_analysis:
        _mk_env(tmp_path, rid, "analysis_pre_join_clean",
                {"clean_values": _clean_rows(), "user_confirmed": False})


def test_clean_confirm_writeback(client, tmp_path, stub_advance):
    """清洗门前置特例:写回 analysis_pre_join_clean 信封 user_confirmed=true,
    config data.clean_rules 整体替换;写回后后台 advance 被触发"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_clean(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "pre_join_clean", "decisions": {"clean_values": _clean_rows()}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_pre_join_clean.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is True
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["data"]["clean_rules"] == _clean_rows()
    assert stub_advance == [rid]


def test_clean_confirm_missing_analysis_envelope_ok(client, tmp_path, stub_advance):
    """分析异步辅助:分析信封缺失也可确认,建最小合法信封 user_confirmed=true"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_clean(tmp_path, rid, with_analysis=False)
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "pre_join_clean", "decisions": {"clean_values": _clean_rows()}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_pre_join_clean.json").read_text(encoding="utf-8"))
    assert env["status"] == "success" and env["results"]["user_confirmed"] is True


@pytest.mark.parametrize("dec", [
    {"clean_values": [_clean_rows()[0]]},  # 未覆盖全部 feature 列
    {"clean_values": _clean_rows() + [_clean_rows()[0]]},  # 重复行
    {"clean_values": [{"file_key": "data_x_1", "col": "f9", "values": [], "fill": None}]},  # 非 feature 列
    {"clean_values": [{"file_key": "data_x_1", "col": "f0", "values": [-999], "fill": "x"},
                      {"file_key": "data_x_1", "col": "f1", "values": [], "fill": None}]},  # fill 非法
    {"clean_values": [{"file_key": "data_x_1", "col": "f0", "values": -999, "fill": None},
                      {"file_key": "data_x_1", "col": "f1", "values": [], "fill": None}]},  # values 非列表
    {}])
def test_clean_confirm_invalid_400(client, tmp_path, stub_advance, dec):
    """clean_values 覆盖/重复/列归属/values/fill 校验失败 → 400,信封不写回"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_clean(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "pre_join_clean", "decisions": dec})
    assert resp.status_code == 400
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_pre_join_clean.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is False
    assert not stub_advance


def _pause_final(tmp_path, rid):
    _prefix(tmp_path, rid, "final_var_select")
    _mk_env(tmp_path, rid, "analysis_final_var_select",
            {"feature_stats": [{"feature": "a"}, {"feature": "b"}],
             "llm_advice": None, "user_confirmed": False})


def test_final_confirm_writeback(client, tmp_path, stub_advance):
    """终筛门前置特例:写回 analysis_final_var_select 信封 user_confirmed=true,
    config screen_options.manual_drop 整体替换"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_final(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "final_var_select", "decisions": {"manual_drop": ["b"]}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_final_var_select.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is True
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["screen_options"]["manual_drop"] == ["b"]
    assert stub_advance == [rid]


def test_final_confirm_empty_drop_ok(client, tmp_path, stub_advance):
    """manual_drop 空列表=全保留,合法确认"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_final(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "final_var_select", "decisions": {"manual_drop": []}})
    assert resp.status_code == 200
    _wait_bg(rid)
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["screen_options"]["manual_drop"] == []


@pytest.mark.parametrize("dec", [{"manual_drop": ["c"]}, {"manual_drop": ["a", "a"]},
                                 {"manual_drop": "b"}, {}])
def test_final_confirm_invalid_manual_drop_400(client, tmp_path, stub_advance, dec):
    """manual_drop 非列表/含非存活指标/重复 → 400,信封不写回"""
    rid = client.post("/api/runs").json()["run_id"]
    _pause_final(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "final_var_select", "decisions": dec})
    assert resp.status_code == 400
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_final_var_select.json").read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is False


def _pause_hyper(tmp_path, rid):
    _prefix(tmp_path, rid, "hyperparam_choose")
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    keys = list(cfg["search"]["search_space"])
    row = {"trial_id": 3, "status": "OK", "objective_value": 0.8, **{k: 1 for k in keys}}
    _mk_env(tmp_path, rid, "hyperparam_choose",
            {"candidates": [row], "sort_rules": [], "chosen_params": {k: 1 for k in keys},
             "chosen_by": "user", "trial_id": 3, "user_confirmed": False})
    return keys


def test_hyper_confirm_writeback(client, tmp_path, stub_advance):
    rid = client.post("/api/runs").json()["run_id"]
    keys = _pause_hyper(tmp_path, rid)
    dec = {"trial_id": 3, "chosen_params": {k: 2 for k in keys}}
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "hyperparam_choose", "decisions": dec})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_hyperparam_choose.json").read_text(encoding="utf-8"))
    assert env["results"]["trial_id"] == 3
    assert env["results"]["chosen_params"] == {k: 2 for k in keys}
    assert env["results"]["chosen_by"] == "user" and env["results"]["user_confirmed"] is True


def test_hyper_confirm_bad_trial_400(client, tmp_path, stub_advance):
    rid = client.post("/api/runs").json()["run_id"]
    keys = _pause_hyper(tmp_path, rid)
    dec = {"trial_id": 999, "chosen_params": {k: 1 for k in keys}}
    resp = client.post(f"/api/runs/{rid}/confirm", json={"step": "hyperparam_choose", "decisions": dec})
    assert resp.status_code == 400


def test_retry_gate(client, tmp_path, stub_advance):
    """重试门控:pending 无失败信封→409;落失败信封后→200 且 advance 触发;paused→409"""
    rid = client.post("/api/runs").json()["run_id"]
    assert client.post(f"/api/runs/{rid}/retry").status_code == 409  # pending 无失败信封
    _mk_env(tmp_path, rid, "data_peek", status="error")
    resp = client.post(f"/api/runs/{rid}/retry")
    assert resp.status_code == 200 and resp.json()["step"] == "data_peek"
    _wait_bg(rid)
    assert stub_advance == [rid]
    assert stub_advance.flags[-1] is True  # retry 用户显式触发视为放行
    # paused 场景不可重试
    rid2 = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid2)
    assert client.post(f"/api/runs/{rid2}/retry").status_code == 409


@pytest.mark.parametrize("step", ["pre_join_clean", "fst_var_select", "final_var_select"])
@pytest.mark.parametrize("with_error", [False, True])
def test_analysis_endpoint_triggers_bg(client, tmp_path, monkeypatch, step, with_error):
    """异步前置分析入口:无分析 success 信封(有/无失败信封)→ 200 analyzing;
    后台线程直调分析 Agent(打桩,不触真实 LLM/子进程),等线程结束再断言"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, step)  # 无 analysis 信封 → paused+analysis_pending
    if with_error:
        _mk_env(tmp_path, rid, f"analysis_{step}", status="error")
    calls = []

    class _FakeAnalysis:
        def call(self, params, **kw):
            p = json.loads(params)
            calls.append(p["step"])
            out = server.write_artifact(rid, p["step"], "tests/stub", params=p, status="success",
                                        results={"user_confirmed": False}, summary={"stub": True},
                                        name=f"{rid}_analysis_{p['step']}.json")
            return json.dumps({"out": out, "status": "success", "summary": {}, "exit_code": 0},
                              ensure_ascii=False)

    monkeypatch.setitem(server.TOOL_REGISTRY, "analysis_agent", _FakeAnalysis)
    resp = client.post(f"/api/runs/{rid}/analysis", json={"step": step})
    assert resp.status_code == 200
    assert resp.json() == {"run_id": rid, "step": step, "status": "analyzing"}
    sess = server._get_session(rid)
    for _ in range(500):  # 等后台线程 finally 清 inflight(最长 5 秒)
        with sess.analysis_inflight_lock:
            if step not in sess.analysis_inflight:
                break
        threading.Event().wait(0.01)
    assert calls == [step]
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_{step}.json").read_text(encoding="utf-8"))
    assert env["status"] == "success"


@pytest.mark.parametrize("step", ["pre_join_clean", "fst_var_select", "final_var_select"])
def test_run_status_analysis_failure(client, tmp_path, stub_advance, step):
    """分析失败不阻塞确认:前置分析失败信封存在 → run 状态=待确认(paused),
    失败详情经 /steps analysis_error_envelope 下发(确认卡呈现)"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, step)
    _mk_env(tmp_path, rid, f"analysis_{step}", status="error")
    runs = client.get("/api/runs").json()["runs"]
    row = next(r for r in runs if r["run_id"] == rid)
    assert row["status"] == "待确认" and row["state"] == "paused"
    steps = client.get(f"/api/runs/{rid}/steps").json()["steps"]
    item = next(s for s in steps if s["step"] == step)
    assert item["analysis_error_envelope"]["error"]["code"] == "business_error"


def test_dispatch_release_channels(client, tmp_path, stub_advance, monkeypatch):
    """放行通道:chat「继续」→dispatch_approved=True,普通 query→False;
    confirm 写回视为放行→True(执行一步即停,后续步骤仍须调度门)"""
    monkeypatch.setitem(server.LLM_config, "api_key", "test-key")

    class _Bot:
        def run(self, messages):
            yield [{"role": "assistant", "content": "ok"}]

    monkeypatch.setattr(server, "build_main_agent", lambda cfg, **k: _Bot())
    monkeypatch.setattr(server, "parse_query", lambda *a, **k: {"intent": "chat", "params": {}})
    rid = client.post("/api/runs").json()["run_id"]
    client.post(f"/api/runs/{rid}/chat", json={"query": "继续"})
    assert stub_advance.flags[-1] is True
    client.post(f"/api/runs/{rid}/chat", json={"query": "看看进度"})
    assert stub_advance.flags[-1] is False
    # confirm 通路:确认写回视为放行,后台推进执行一步即停
    rid2 = client.post("/api/runs").json()["run_id"]
    _pause_role(tmp_path, rid2)
    resp = client.post(f"/api/runs/{rid2}/confirm",
                       json={"step": "column_role_infer", "decisions": _dec_roles()})
    assert resp.status_code == 200
    _wait_bg(rid2)
    assert stub_advance.flags[-1] is True


def test_chat_json_register_no_execute(client, tmp_path, stub_advance, monkeypatch):
    """JSON 登记只登记不执行:dispatch_approved=False、不传 rerun,入参并入会话"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": "data/x.csv"}}))
    assert stub_advance.flags[-1] is False
    assert stub_advance.reruns[-1] is None
    sess = server._get_session(rid)
    assert sess.step_params["data_peek"] == {"input": "data/x.csv"}


def test_chat_peek_rerun_wiring(client, tmp_path, stub_advance, monkeypatch):
    """data_peek 重入接线:信封已存在+新登记 → 放行轮 rerun_step=data_peek,标记消耗后清除;
    首次登记(无信封)放行轮不传 rerun"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    # 首次登记:无信封,放行轮不传 rerun
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": "data/a.csv"}}))
    _chat_sse(client, rid, "继续")
    assert stub_advance.reruns[-1] is None and stub_advance.flags[-1] is True
    # 信封已存在再登记新文件:登记轮不执行,放行轮强制重入,再下一放行轮标记已清
    _mk_env(tmp_path, rid, "data_peek")
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": "data/b.csv"}}))
    assert stub_advance.flags[-1] is False and stub_advance.reruns[-1] is None
    _chat_sse(client, rid, "继续")
    assert stub_advance.reruns[-1] == "data_peek" and stub_advance.flags[-1] is True
    _chat_sse(client, rid, "继续")
    assert stub_advance.reruns[-1] is None


#============== peek 拆分队列(B1:多文件 list 拆分登记,逐轮一文件) ===============

def test_chat_json_list_input_split(client, tmp_path, stub_advance, monkeypatch):
    """B1:input 为合法路径 list → 拆分登记:首文件入 step_params,余值入 peek_queue;
    登记轮不执行(调度门未放行)、零信封;队列随会话记忆持久化"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    q = json.dumps({"data_peek": {"input": ["data/a.csv", "data/b.csv", "data/c.csv"]}})
    body = _chat_sse(client, rid, q)
    assert '"type": "error"' not in body
    assert stub_advance.flags[-1] is False  # 登记轮不执行
    sess = server._get_session(rid)
    assert sess.step_params["data_peek"] == {"input": "data/a.csv"}
    assert sess.peek_queue == ["data/b.csv", "data/c.csv"]
    assert not list((tmp_path / "runs").glob("*/artifacts/*")) and not list((tmp_path / "runs").glob("*/errors/*"))
    server._sessions.clear()  # 重启恢复队列不丢
    assert server._get_session(rid).peek_queue == ["data/b.csv", "data/c.csv"]


def test_chat_nl_list_input_split(client, tmp_path, stub_advance, monkeypatch):
    """B1:自然语言解析出路径 list 与 JSON 直发同拆分口径"""
    _stub_bot(monkeypatch)
    monkeypatch.setattr(server, "parse_query",
                        lambda *a, **k: {"intent": "params",
                                         "params": {"data_peek": {"input": ["data/a.csv", "data/b.csv"]}}})
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, "窥探 data/a.csv 和 data/b.csv")
    sess = server._get_session(rid)
    assert sess.step_params["data_peek"] == {"input": "data/a.csv"}
    assert sess.peek_queue == ["data/b.csv"]


def test_chat_json_bad_list_rejected_with_value(client, tmp_path, stub_advance, monkeypatch):
    """B1:list 含占位/目录/非字符串/空 list → 整组拒绝带原值,不登记、不推进、零信封"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    sess = server._get_session(rid)
    for bad in (["data/a.csv", "<文件路径>"], ["data/a.csv", str(tmp_path)], ["data/a.csv", 3], []):
        body = _chat_sse(client, rid, json.dumps({"data_peek": {"input": bad}}))
        assert "未登记" in body
        # 原值断言取 display 原文(SSE JSON 序列化会转义内层引号)
        assert json.dumps(bad, ensure_ascii=False) in sess.display[-1]["content"]
    assert "data_peek" not in sess.step_params and sess.peek_queue == []
    assert not stub_advance
    assert not list((tmp_path / "runs").glob("*/artifacts/*")) and not list((tmp_path / "runs").glob("*/errors/*"))


def test_peek_single_register_clears_queue(client, tmp_path, stub_advance, monkeypatch):
    """B1:已有拆分队列时单文件新登记 → 替换登记并清空旧队列"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": ["data/a.csv", "data/b.csv"]}}))
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": "data/d.csv"}}))
    sess = server._get_session(rid)
    assert sess.step_params["data_peek"] == {"input": "data/d.csv"}
    assert sess.peek_queue == []


def test_peek_queue_consumed_after_success(client, tmp_path, monkeypatch):
    """B1:放行轮 data_peek 成功且队列非空 → 自动登记下一文件、rerun_peek=True、
    状态覆写 data_peek await_dispatch(executed 保留),用户消息附队列注记;
    下一放行轮 rerun_step=data_peek 执行队列文件"""
    _stub_bot(monkeypatch)
    calls = []

    def fake(run_id, config=None, step_params=None, on_event=None, required_params=None,
             dispatch_approved=False, rerun_step=None):
        calls.append({"approved": dispatch_approved, "rerun": rerun_step,
                      "input": (step_params or {}).get("data_peek", {}).get("input")})
        if dispatch_approved and len([c for c in calls if c["approved"]]) == 1:
            return {"state": "await_dispatch", "step": "column_role_infer", "agent": "preprocess_agent",
                    "summary": {}, "executed": [{"step": "data_peek", "status": "success", "summary": {}}]}
        return {"state": "await_dispatch", "step": "data_peek", "agent": "preprocess_agent",
                "summary": {}, "executed": []}

    monkeypatch.setattr(server, "advance", fake)
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": ["data/a.csv", "data/b.csv", "data/c.csv"]}}))
    sess = server._get_session(rid)
    body = _chat_sse(client, rid, "继续")
    assert calls[1]["approved"] is True and calls[1]["input"] == "data/a.csv"
    assert sess.step_params["data_peek"] == {"input": "data/b.csv"}
    assert sess.peek_queue == ["data/c.csv"] and sess.rerun_peek is True
    assert '"await_dispatch"' in body and '"step": "data_peek"' in body
    assert "[peek拆分队列]" in sess.messages[-2]["content"]
    _chat_sse(client, rid, "继续")
    assert calls[2]["rerun"] == "data_peek" and calls[2]["input"] == "data/b.csv"
    assert sess.rerun_peek is False


def test_early_exit_echo_keeps_user_query(client, tmp_path, stub_advance, monkeypatch):
    """T1:三个确定性早退分支用户原话均入 messages(下轮 LLM 可见,防失忆让用户重发),
    拒绝注记带原值;msg_marks 与 display 1:1 对齐(回退截断锚不漂移)"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    sess = server._get_session(rid)
    # 开场引导:create_run 注入系统注记+display 条目(step_idx=None),后续下标整体偏移 1
    assert sess.messages[0]["content"].startswith("[系统注记] 新 run 已启动")
    assert sess.display[0]["role"] == "assistant" and sess.display[0]["step_idx"] is None
    assert sess.msg_marks == [0] and len(sess.display) == 1
    # 分支1:非法 list 拒绝——原话与原始 list 值都在 messages
    q = json.dumps({"data_peek": {"input": ["data/a.csv", "<文件路径>"]}})
    _chat_sse(client, rid, q)
    assert sess.messages[1]["content"] == f"[run_id={rid}] {q}"
    assert '"data/a.csv"' in sess.messages[2]["content"] and '"<文件路径>"' in sess.messages[2]["content"]
    assert sess.msg_marks == [0, 1, 2] and len(sess.display) == 3
    # 分支2:目录转文件清单待执行——原话入 messages
    monkeypatch.setattr(server, "parse_query",
                        lambda *a, **k: {"intent": "params", "params": {"data_peek": {"input": str(tmp_path)}}})
    q2 = f"我的数据是 {tmp_path}"
    _chat_sse(client, rid, q2)
    assert sess.messages[3]["content"] == f"[run_id={rid}] {q2}"
    assert "文件清单" in sess.messages[4]["content"]
    assert sess.msg_marks == [0, 1, 2, 3, 4] and len(sess.display) == 5
    # 分支3:JSON 直发文件清单——原话入 messages,结果注记保留专用前缀
    q3 = json.dumps({"list_files": {"input": str(tmp_path)}})
    _chat_sse(client, rid, q3)
    assert sess.messages[5]["content"] == f"[run_id={rid}] {q3}"
    assert "[系统注记] 通用工具 文件清单(list_files)" in sess.messages[6]["content"]
    assert sess.msg_marks == [0, 1, 2, 3, 4, 5, 6] and len(sess.display) == 7


def test_chat_legacy_session_list_need_params(client, tmp_path, monkeypatch):
    """重现缺陷1b:旧 server 已把 list 登记进 session.json,重启后「继续」→
    advance 类型门视同缺键 need_params 引导,不裸抛异常、不落失败信封"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    sp = tmp_path / "runs" / rid / "session" / "session.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"messages": [], "display": [], "msg_marks": [], "notes": [],
                              "step_params": {"data_peek": {"input": ["data/a.csv", "data/b.csv"]}},
                              "rerun_peek": False, "pending_list_files": None, "events": []},
                             ensure_ascii=False), encoding="utf-8")
    server._sessions.clear()  # 强制从磁盘恢复(模拟服务重启)
    body = _chat_sse(client, rid, "继续")
    assert '"type": "error"' not in body
    assert '"need_params"' in body
    assert not list((tmp_path / "runs").glob("*/errors/*"))


def test_chat_turn_exception_writes_error_envelope(client, tmp_path, monkeypatch):
    """协议4.5/5.3:对话轮未知异常 → 先落失败信封 errors/ 再回 error 事件,
    error.code=unknown_error,含 message 与可执行 hint"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]

    def _boom(*a, **k):
        raise RuntimeError("探针异常")

    monkeypatch.setattr(server, "advance", _boom)
    body = _chat_sse(client, rid, "继续")
    assert '"type": "error"' in body
    env_path = tmp_path / "runs" / rid / "errors" / f"{rid}_data_peek.json"
    assert env_path.exists()
    env = json.loads(env_path.read_text(encoding="utf-8"))
    assert env["status"] == "error" and env["error"]["code"] == "unknown_error"
    assert "探针异常" in env["error"]["message"] and env["error"]["hint"]


def test_chat_data_dir_reroutes_list_files(client, tmp_path, stub_advance, monkeypatch):
    """重现缺陷:用户给目录(非文件)不得登记 data_peek 待执行,
    转文件清单待执行回显,advance 不触发、零信封"""
    _stub_bot(monkeypatch)
    monkeypatch.setattr(server, "parse_query",
                        lambda *a, **k: {"intent": "params", "params": {"data_peek": {"input": str(tmp_path)}}})
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, f"我的数据是 {tmp_path}")
    assert not stub_advance
    assert "文件清单" in body and "继续" in body
    sess = server._get_session(rid)
    assert sess.pending_list_files == {"input": str(tmp_path)}
    assert "data_peek" not in sess.step_params
    assert not list((tmp_path / "runs").glob("*/artifacts/*")) and not list((tmp_path / "runs").glob("*/errors/*"))


def test_chat_placeholder_not_registered(client, tmp_path, stub_advance, monkeypatch):
    """重现缺陷:占位形态入参 JSON/自然语言两路均不登记(视同缺键),
    放行轮交缺参门引导补参,不落失败信封"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, json.dumps({"data_peek": {"input": "<文件路径>"}}))
    sess = server._get_session(rid)
    assert "data_peek" not in sess.step_params
    monkeypatch.setattr(server, "parse_query",
                        lambda *a, **k: {"intent": "params", "params": {"data_peek": {"input": "<文件路径>"}}})
    _chat_sse(client, rid, "我的数据是 <文件路径>")
    assert "data_peek" not in sess.step_params
    _chat_sse(client, rid, "继续")
    assert stub_advance.flags[-1] is True
    assert not list((tmp_path / "runs").glob("*/errors/*"))


def test_run_config_readonly(client):
    """GET config:run 级 config 只读透传(确认卡预填数据源)"""
    rid = client.post("/api/runs").json()["run_id"]
    data = client.get(f"/api/runs/{rid}/config").json()
    assert data["run_id"] == rid
    assert "screen_rules" in data["config"] and "search_space" in data["config"]["search"]
    # F3:locked_roles 下发,前端角色卡据此锁定 {ROLE}_COL 大写新列名
    assert data["locked_roles"] == list(server.LOCKED_ROLES)
    assert "target" in data["locked_roles"] and "feature" not in data["locked_roles"]


#============== T6:rollback 回退(步骤断点级) ===============

def _full_to_cluster(tmp_path, rid):
    """落 data_peek..correlation_cluster success(stat_wide_merge 带 waterfall+analysis 确认)"""
    _prefix(tmp_path, rid, "correlation_cluster")
    _mk_env(tmp_path, rid, "correlation_cluster")


def test_rollback_preview_plan(client, tmp_path):
    """预清单:目标步及下游信封将删、analysis 联删;上游保留;目标≠初筛无改键项"""
    rid = client.post("/api/runs").json()["run_id"]
    _full_to_cluster(tmp_path, rid)
    resp = client.get(f"/api/runs/{rid}/rollback", params={"step": "psi_stats"})
    assert resp.status_code == 200
    plan = resp.json()
    dele = set(plan["will_delete"])
    assert f"runs/{rid}/artifacts/{rid}_psi_stats.json" in dele
    assert f"runs/{rid}/artifacts/{rid}_stat_wide_merge.json" in dele
    assert f"runs/{rid}/artifacts/{rid}_correlation_cluster.json" in dele
    assert f"runs/{rid}/artifacts/{rid}_analysis_fst_var_select.json" in dele
    assert f"runs/{rid}/artifacts/{rid}_iv_decay_stats.json" not in dele  # 上游保留
    assert plan["will_modify"] == []


def test_rollback_executes_and_relocates(client, tmp_path):
    """执行:目标及下游信封删除、上游保留;locate_next 自然重定位到目标步 pending"""
    rid = client.post("/api/runs").json()["run_id"]
    _full_to_cluster(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/rollback", json={"step": "psi_stats"})
    assert resp.status_code == 200
    for s in ("psi_stats", "stat_wide_merge", "correlation_cluster", "analysis_fst_var_select"):
        assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_{s}.json").exists()
    assert (tmp_path / "runs" / rid / "artifacts" / f"{rid}_iv_decay_stats.json").exists()
    loc = server.locate_next(rid)
    assert loc["state"] == "pending" and loc["step"] == "psi_stats"


def test_rollback_fst_special(client, tmp_path):
    """初筛特例:stat_wide_merge 信封本体保留、仅删 results.waterfall 键;
    analysis 信封联删;locate 返 paused+analysis_pending(前置分析异步辅助)"""
    rid = client.post("/api/runs").json()["run_id"]
    _full_to_cluster(tmp_path, rid)
    resp = client.post(f"/api/runs/{rid}/rollback", json={"step": "fst_var_select"})
    assert resp.status_code == 200
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_stat_wide_merge.json").read_text(encoding="utf-8"))
    assert "waterfall" not in env["results"] and env["status"] == "success"
    assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_fst_var_select.json").exists()
    assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_correlation_cluster.json").exists()
    loc = server.locate_next(rid)
    assert loc["state"] == "paused" and loc["step"] == "fst_var_select"
    assert loc["agent"] == "screen_agent" and loc["analysis_pending"] is True


def test_rollback_final_special(client, tmp_path):
    """终筛回退:final 自身信封与 analysis_final 联删、上游保留;
    locate 返 paused+analysis_pending(前置分析异步辅助)"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "bayes_search")  # 含 final success + analysis_final 确认
    resp = client.post(f"/api/runs/{rid}/rollback", json={"step": "final_var_select"})
    assert resp.status_code == 200
    assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_final_var_select.json").exists()
    assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_final_var_select.json").exists()
    assert (tmp_path / "runs" / rid / "artifacts" / f"{rid}_stat_wide_complete.json").exists()
    loc = server.locate_next(rid)
    assert loc["state"] == "paused" and loc["step"] == "final_var_select"
    assert loc["agent"] == "screen_agent" and loc["analysis_pending"] is True


def test_rollback_gates(client, tmp_path):
    """门控:非法步骤 400;目标步未完成 409;run 忙 409"""
    rid = client.post("/api/runs").json()["run_id"]
    assert client.post(f"/api/runs/{rid}/rollback", json={"step": "not_a_step"}).status_code == 400
    assert client.post(f"/api/runs/{rid}/rollback", json={"step": "data_peek"}).status_code == 409
    _mk_env(tmp_path, rid, "data_peek")
    sess = server._get_session(rid)
    sess.lock.acquire()
    try:
        assert client.post(f"/api/runs/{rid}/rollback", json={"step": "data_peek"}).status_code == 409
    finally:
        sess.lock.release()


def test_rollback_truncates_display_and_messages(client, tmp_path):
    """对话回撤:首个锚≥目标的轮起截断 display/messages;confirm 注记按步序联删"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "stat_wide_merge")  # data_peek..psi_stats success
    sess = server._get_session(rid)
    sess.messages = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
                     {"role": "user", "content": "[系统注记] 列角色推断"},
                     {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]
    sess.display = [{"role": "user", "content": "q1", "step_idx": 1},
                    {"role": "assistant", "content": "a1", "step_idx": 1},
                    {"role": "user", "content": "q2", "step_idx": 6},
                    {"role": "assistant", "content": "a2", "step_idx": 6}]
    sess.msg_marks = [0, 1, 3, 4]
    sess.notes = [(2, 1)]
    assert client.post(f"/api/runs/{rid}/rollback", json={"step": "psi_stats"}).status_code == 200
    assert [d["content"] for d in sess.display] == ["q1", "a1"]
    assert [m["content"] for m in sess.messages] == ["q1", "a1", "[系统注记] 列角色推断"]
    assert sess.notes == [(2, 1)]
    # 再回退到列角色推断:注记步序≥目标,联删
    assert client.post(f"/api/runs/{rid}/rollback", json={"step": "column_role_infer"}).status_code == 200
    assert sess.display == [] and sess.messages == [] and sess.notes == []


def test_turn_anchor():
    """轮锚:executed 与 locate 步的最大注册表序;done=末步;空轮 None"""
    steps = [s["step"] for s in server.WORKFLOW]
    st = {"state": "paused", "step": "fst_var_select",
          "executed": [{"step": "psi_stats"}, {"step": "stat_wide_merge"}]}
    assert server._turn_anchor(st) == steps.index("fst_var_select")
    assert server._turn_anchor({"state": "done", "executed": []}) == len(steps) - 1
    assert server._turn_anchor({"state": "pending", "step": "data_peek", "executed": []}) == 0


#============== 消息删除预清单(成对范围,与 DELETE 同源) ===============

def test_msg_delete_preview_and_delete_consistent(client, tmp_path):
    """预清单:成对范围条数+角色摘要,只读零变动;与实际 DELETE 删除数一致;长文摘要 60 字截断"""
    rid = client.post("/api/runs").json()["run_id"]
    sess = server._get_session(rid)
    long_a = "答" * 70
    sess.messages = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": long_a},
                     {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]
    sess.display = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": long_a},
                    {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]
    sess.msg_marks = [0, 1, 2, 3]
    sess.notes = []
    resp = client.get(f"/api/runs/{rid}/messages/0/delete_preview")
    assert resp.status_code == 200
    plan = resp.json()
    assert plan["removed"] == 2
    assert [it["role"] for it in plan["items"]] == ["user", "assistant"]
    assert plan["items"][0]["summary"] == "q1"
    assert plan["items"][1]["summary"] == "答" * 60 + "…"
    assert len(sess.display) == 4  # 只读零变动
    r = client.delete(f"/api/runs/{rid}/messages/0")
    assert r.status_code == 200 and r.json()["removed"] == plan["removed"]
    assert [d["content"] for d in sess.display] == ["q2", "a2"]


def test_msg_delete_preview_gates(client, tmp_path):
    """门控:非 user 条目/越界 index 400;末条 user 范围至 display 末尾"""
    rid = client.post("/api/runs").json()["run_id"]
    sess = server._get_session(rid)
    sess.messages = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    sess.display = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    sess.msg_marks = [0, 1]
    sess.notes = []
    assert client.get(f"/api/runs/{rid}/messages/1/delete_preview").status_code == 400
    assert client.get(f"/api/runs/{rid}/messages/9/delete_preview").status_code == 400
    plan = client.get(f"/api/runs/{rid}/messages/0/delete_preview").json()
    assert plan["removed"] == 2  # 无下一 user:至末尾


#============== T7:文件预览扩展(xlsx 前5行 + 其余 utf-8 全文 text) ===============

def test_preview_text_full(client, tmp_path):
    """py/md/txt 全文返回 kind=text,内容逐字一致(含中文与多行)"""
    content = "# 标题\nprint('你好')\n\n末行"
    for name in ("a.py", "b.md", "c.txt"):
        (tmp_path / name).write_text(content, encoding="utf-8")
        resp = client.get("/api/fs/preview", params={"path": name})
        assert resp.status_code == 200
        data = resp.json()
        assert data["kind"] == "text" and data["name"] == name
        assert data["text"] == content


def test_preview_xlsx_first5(client, tmp_path):
    """xlsx 表头+前 5 行,kind=table(与 csv 同构)"""
    import pandas as pd
    df = pd.DataFrame({"a": range(10), "b": [f"v{i}" for i in range(10)]})
    df.to_excel(tmp_path / "t.xlsx", index=False, engine="xlsxwriter")
    resp = client.get("/api/fs/preview", params={"path": "t.xlsx"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["kind"] == "table" and data["columns"] == ["a", "b"]
    assert data["rows"] == [[i, f"v{i}"] for i in range(5)]


def test_preview_non_utf8_400(client, tmp_path):
    """非 utf-8 字节文件 → 400,提示无法预览"""
    (tmp_path / "bin.txt").write_bytes(b"\xff\xfe\x00\x81")
    resp = client.get("/api/fs/preview", params={"path": "bin.txt"})
    assert resp.status_code == 400 and "utf-8" in resp.json()["detail"]


#============== T8:run 删除(预清单→确认→执行,runs/{run_id} 整目录,会话联删) ===============

def _mk_run_files(tmp_path, rid):
    """run 目录五产物子目录各落一个 {rid}_* 文件;返回相对路径集合(config 由起 run 已建)"""
    rels = set()
    for d, name in (("artifacts", f"{rid}_data_peek.json"), ("errors", f"{rid}_psi_stats.json"),
                    ("data", f"{rid}_joined.csv"), ("models", f"{rid}_model.txt"),
                    ("reports", f"{rid}_final_report.xlsx")):
        p = tmp_path / "runs" / rid / d
        p.mkdir(parents=True, exist_ok=True)
        (p / name).write_text("x", encoding="utf-8")
        rels.add(f"runs/{rid}/{d}/{name}")
    rels.add(f"runs/{rid}/config.json")
    return rels


def test_delete_plan_matches_exec(client, tmp_path):
    """GET 预清单=POST 实删 deleted;五目录+config+会话记忆零残留
    (create_run 即落 runs/{rid}/session/session.json 开场引导,删除清单既有口径含该文件)"""
    rid = client.post("/api/runs").json()["run_id"]
    rels = _mk_run_files(tmp_path, rid) | {f"runs/{rid}/session/session.json"}
    plan = client.get(f"/api/runs/{rid}/delete")
    assert plan.status_code == 200
    assert set(plan.json()["will_delete"]) == rels
    resp = client.post(f"/api/runs/{rid}/delete")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "deleted" and set(body["deleted"]) == rels
    for rel in rels:
        assert not (tmp_path / rel).exists()


def test_delete_isolated_and_session_pop(client, tmp_path):
    """他 run 文件零变动;会话内存联删(_sessions pop)。
    他 run 手工落 config 构造:new_run_id 秒级精度,同秒两次起 run 会撞号,测试不依赖时钟"""
    rid = client.post("/api/runs").json()["run_id"]
    other = "20990101_000001"
    other_cfg = tmp_path / "runs" / other / "config.json"
    other_cfg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tmp_path / "config" / "default_config.json", other_cfg)
    _mk_run_files(tmp_path, rid)
    other_rels = _mk_run_files(tmp_path, other)
    server._get_session(rid)
    assert rid in server._sessions
    assert client.post(f"/api/runs/{rid}/delete").status_code == 200
    assert rid not in server._sessions
    for rel in other_rels:
        assert (tmp_path / rel).exists()


def test_delete_busy_409(client, tmp_path):
    """run 忙(锁被占)→ 409,文件零删除"""
    rid = client.post("/api/runs").json()["run_id"]
    rels = _mk_run_files(tmp_path, rid)
    sess = server._get_session(rid)
    sess.lock.acquire()
    try:
        assert client.post(f"/api/runs/{rid}/delete").status_code == 409
    finally:
        sess.lock.release()
    for rel in rels:
        assert (tmp_path / rel).exists()


def test_delete_gates(client):
    """门控:非法 run_id 400;run 不存在(config 与产物目录皆无)404(GET/POST 同口径)"""
    assert client.get("/api/runs/bad_id/delete").status_code == 400
    assert client.post("/api/runs/bad_id/delete").status_code == 400
    assert client.get("/api/runs/20990101_000000/delete").status_code == 404
    assert client.post("/api/runs/20990101_000000/delete").status_code == 404


def test_delete_config_missing_dirs_only(client, tmp_path):
    """config 缺失但 run 目录 artifacts/errors 子目录残留(含 .DS_Store 杂物):
    列表可见即可删——预清单/删除 200,杂物入清单,目录移除,列表消失"""
    rid = "20990101_000002"
    for d in ("artifacts", "errors"):
        sub = tmp_path / "runs" / rid / d
        sub.mkdir(parents=True)
        (sub / ".DS_Store").write_bytes(b"x")
    assert rid in {r["run_id"] for r in client.get("/api/runs").json()["runs"]}
    plan = client.get(f"/api/runs/{rid}/delete")
    assert plan.status_code == 200
    assert set(plan.json()["will_delete"]) == {f"runs/{rid}/artifacts/.DS_Store", f"runs/{rid}/errors/.DS_Store"}
    resp = client.post(f"/api/runs/{rid}/delete")
    assert resp.status_code == 200
    assert not (tmp_path / "runs" / rid / "artifacts").exists()
    assert not (tmp_path / "runs" / rid / "errors").exists()
    assert rid not in {r["run_id"] for r in client.get("/api/runs").json()["runs"]}


#============== T9:详情用户命令模板(param_template) ===============

def test_param_template_only_three_steps(client):
    """/steps 中 param_template 恰 data_peek/column_role_infer/data_join 三步非空,其余 null"""
    rid = client.post("/api/runs").json()["run_id"]
    steps = client.get(f"/api/runs/{rid}/steps").json()["steps"]
    non_null = {s["step"]: s["param_template"] for s in steps if s["param_template"] is not None}
    assert set(non_null) == {"data_peek", "column_role_infer", "data_join"}
    assert non_null["data_peek"] == {"data_peek": {"input": "<待窥探文件路径>"}}
    assert non_null["column_role_infer"] == {"column_role_infer": {"data_y": "<标签文件 file_key>"}}
    assert non_null["data_join"] == {"data_join": {"precheck": False, "force": False}}
    assert len(steps) == 19


#============== T10:run_id 同秒撞号去重 ===============

def _fake_clock(monkeypatch, io_utils, start):
    """假时钟:now 固定起点;sleep 每次推进 1 秒(确定性重现同秒场景,不依赖真实时钟)"""
    import time
    from datetime import timedelta
    clock = {"now": start}

    class FakeDatetime:
        @staticmethod
        def now():
            return clock["now"]

    monkeypatch.setattr(io_utils, "datetime", FakeDatetime)
    monkeypatch.setattr(time, "sleep", lambda sec: clock.update(now=clock["now"] + timedelta(seconds=1)))


def test_new_run_id_waits_next_second(tmp_path, monkeypatch):
    """重现:已存在同号 run 级 config → new_run_id 不得返回撞号,须等下一秒"""
    from datetime import datetime
    from tools.common import io_utils
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "runs" / "20261208_090000" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{}", encoding="utf-8")
    _fake_clock(monkeypatch, io_utils, datetime(2026, 12, 8, 9, 0, 0))
    assert io_utils.new_run_id() == "20261208_090001"


def test_new_run_id_no_collision_unchanged(tmp_path, monkeypatch):
    """无撞号:当前秒空闲 → 原样返回当前秒,不等待"""
    from datetime import datetime
    from tools.common import io_utils
    monkeypatch.chdir(tmp_path)
    (tmp_path / "runs").mkdir(parents=True)
    _fake_clock(monkeypatch, io_utils, datetime(2026, 12, 8, 9, 0, 0))
    assert io_utils.new_run_id() == "20261208_090000"


def test_create_run_same_second_unique(client):
    """端到端:连续两次起 run(同秒)→ run_id 必须不同,run 级 config 各自独立"""
    a = client.post("/api/runs").json()["run_id"]
    b = client.post("/api/runs").json()["run_id"]
    assert a != b


#============== T11:通用工具 文件清单(list_files)chat 通路 ===============

def _stub_bot(monkeypatch):
    monkeypatch.setitem(server.LLM_config, "api_key", "test-key")

    class _Bot:
        def run(self, messages):
            yield [{"role": "assistant", "content": "ok"}]

    monkeypatch.setattr(server, "build_main_agent", lambda cfg, **k: _Bot())


def _chat_sse(client, rid, query):
    with client.stream("POST", f"/api/runs/{rid}/chat", json={"query": query}) as r:
        assert r.status_code == 200
        return "".join(r.iter_text())


def test_chat_list_files_markdown(client, tmp_path, stub_advance, monkeypatch):
    """JSON 含 list_files 键 → 清单 Markdown 原文直回 CHAT;advance 不触发、零信封落库;
    展示历史含清单,结果注记入对话历史供下轮 LLM 可见"""
    _stub_bot(monkeypatch)
    (tmp_path / "f1.txt").write_text("x", encoding="utf-8")
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, json.dumps({"list_files": {"input": str(tmp_path)}}))
    assert '"type": "token"' in body and '"type": "done"' in body
    assert "| 文件名 | 层级 | 绝对路径 |" in body and "f1.txt" in body
    assert not stub_advance
    assert not list((tmp_path / "runs").glob("*/artifacts/*")) and not list((tmp_path / "runs").glob("*/errors/*"))
    hist = client.get(f"/api/runs/{rid}/chat").json()["messages"]
    assert hist[-1]["role"] == "assistant" and "f1.txt" in hist[-1]["content"]
    sess = server._get_session(rid)
    assert "[系统注记] 通用工具 文件清单(list_files)" in sess.messages[-1]["content"]


def test_chat_list_files_bad_dir(client, tmp_path, stub_advance, monkeypatch):
    """目录非法 → 工具业务失败文字回传;不落 errors/、不推进流程"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, json.dumps({"list_files": {"input": str(tmp_path / "no_dir")}}))
    assert "文件清单(list_files)失败" in body
    assert not stub_advance
    assert not list((tmp_path / "runs").glob("*/artifacts/*")) and not list((tmp_path / "runs").glob("*/errors/*"))


def test_chat_list_files_missing_input(client, tmp_path, stub_advance, monkeypatch):
    """缺 input → 引导文字,不调工具、不推进流程"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, json.dumps({"list_files": {}}))
    assert "缺参" in body
    assert not stub_advance


#============== T8:自然语言入参解析 chat 通路 ===============

def _stub_parser(monkeypatch, intent, params=None):
    """parse_query 桩:固定意图返回,避免真实 LLM 调用"""
    monkeypatch.setattr(server, "parse_query", lambda *a, **k: {"intent": intent, "params": params or {}})


def test_chat_nl_params_register_no_execute(client, tmp_path, stub_advance, monkeypatch):
    """自然语言 params 意图:登记入参不执行,解析注记随用户消息附上供 LLM 回显;放行轮执行"""
    _stub_bot(monkeypatch)
    _stub_parser(monkeypatch, "params", {"data_peek": {"input": "data/a.csv"}})
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, "帮我窥探 data/a.csv")
    assert stub_advance.flags[-1] is False
    sess = server._get_session(rid)
    assert sess.step_params["data_peek"] == {"input": "data/a.csv"}
    assert "[自然语言解析入参]" in sess.messages[-2]["content"]
    _chat_sse(client, rid, "继续")  # 前缀放行免解析器
    assert stub_advance.flags[-1] is True


def test_chat_nl_release_intent(client, tmp_path, stub_advance, monkeypatch):
    """自然语言 release 意图(非前缀匹配):视为放行 dispatch_approved=True"""
    _stub_bot(monkeypatch)
    _stub_parser(monkeypatch, "release")
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, "好的,执行吧")
    assert stub_advance.flags[-1] is True


def test_chat_prefix_release_skips_parser(client, tmp_path, stub_advance, monkeypatch):
    """「继续/执行/开始」短指令全匹配放行命中即免解析器 LLM 调用"""
    _stub_bot(monkeypatch)

    def _boom(*a, **k):
        raise AssertionError("短指令放行不应调用解析器")

    monkeypatch.setattr(server, "parse_query", _boom)
    rid = client.post("/api/runs").json()["run_id"]
    _chat_sse(client, rid, "继续")
    assert stub_advance.flags[-1] is True


def test_chat_nl_list_files_pending_then_release(client, tmp_path, stub_advance, monkeypatch):
    """自然语言 list_files 意图:登记 pending 回显不直调;「继续」放行才直调,消耗后清除、不推进 WORKFLOW"""
    _stub_bot(monkeypatch)
    _stub_parser(monkeypatch, "list_files", {"input": str(tmp_path)})
    calls = []

    def fake_run_tool(script, run_id, step, extra_args=None, **kw):
        calls.append(extra_args)
        return json.dumps({"status": "success", "results": {"markdown": "| 文件名 | 层级 | 绝对路径 |\n|---|---|---|\n| f1.txt | 1 | x |"}})

    monkeypatch.setattr(server, "run_tool", fake_run_tool)
    (tmp_path / "f1.txt").write_text("x", encoding="utf-8")
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, "看看目录里有哪些文件")
    assert not calls and not stub_advance
    assert "继续" in body
    sess = server._get_session(rid)
    assert sess.pending_list_files == {"input": str(tmp_path)}
    body2 = _chat_sse(client, rid, "继续")
    assert len(calls) == 1 and calls[0] == ["--input", str(tmp_path)]
    assert not stub_advance and sess.pending_list_files is None
    assert "f1.txt" in body2


def test_chat_nl_list_files_missing_input(client, tmp_path, stub_advance, monkeypatch):
    """自然语言 list_files 缺目录:不登记 pending,引导补参;后续「继续」走 WORKFLOW 放行"""
    _stub_bot(monkeypatch)
    _stub_parser(monkeypatch, "list_files", {})
    rid = client.post("/api/runs").json()["run_id"]
    body = _chat_sse(client, rid, "列出文件")
    assert "目录路径" in body and not stub_advance
    sess = server._get_session(rid)
    assert sess.pending_list_files is None
    _chat_sse(client, rid, "继续")
    assert stub_advance.flags[-1] is True


#============== F1:paused 状态 /events 实时送达(确认卡实时渲染链路) ===============

def test_paused_state_delivered_via_events_realtime(client, tmp_path, monkeypatch):
    """重现 F1:chat 放行轮产 paused 后,state 事件须经 /events SSE 实时送达(前端确认卡依赖此渲染);
    先发探针事件确认订阅就绪,排除断点补发干扰,验证实时推送链路"""
    _stub_bot(monkeypatch)
    rid = client.post("/api/runs").json()["run_id"]
    _mk_env(tmp_path, rid, "data_peek")
    paused = {"state": "paused", "step": "column_role_infer", "agent": "preprocess_agent",
              "summary": {}, "results": {"phase": "roles_pending", "column_roles": _role_rows(),
                                          "user_confirmed": False}, "executed": []}
    monkeypatch.setattr(server, "advance", lambda *a, **k: paused)
    sess = server._get_session(rid)
    probe_seen = threading.Event()
    paused_seen = threading.Event()
    errors = []

    def subscribe():
        try:
            with client.stream("GET", f"/api/runs/{rid}/events") as r:
                for line in r.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    evt = json.loads(line[6:])
                    if evt.get("type") == "probe":
                        probe_seen.set()
                    if evt.get("type") == "state" and evt.get("state") == "paused":
                        assert evt.get("results", {}).get("column_roles"), "paused 事件缺 results.column_roles"
                        paused_seen.set()
                        return
        except Exception as e:
            errors.append(e)

    t = threading.Thread(target=subscribe, daemon=True)
    t.start()
    sess.events.emit({"type": "probe"})
    assert probe_seen.wait(5), "SSE 订阅未就绪(探针未送达)"
    _chat_sse(client, rid, "继续")
    assert paused_seen.wait(5), f"paused 未经 /events 实时送达(errors={errors})"


#============== 任务D:分析未回可确认(最小信封)与 /analysis 门控 ===============

def test_fst_confirm_without_analysis_minimal_envelope(client, tmp_path, stub_advance):
    """分析未回直接确认初筛:分析信封缺失 → 建最小合法信封(user_confirmed=True,八字段齐全)"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "fst_var_select")  # 无 analysis 信封 → paused+analysis_pending
    rules = [{"stat": "iv_total", "op": ">=", "value": 0.05, "level": "exclude"}]
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "fst_var_select", "decisions": {"screen_rules": rules}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_fst_var_select.json").read_text(encoding="utf-8"))
    assert {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"} <= set(env)
    assert env["step"] == "fst_var_select" and env["status"] == "success"
    assert env["results"]["user_confirmed"] is True
    cfg = json.loads((tmp_path / "runs" / rid / "config.json").read_text(encoding="utf-8"))
    assert cfg["screen_rules"] == rules


def test_final_confirm_without_analysis_empty_drop_minimal(client, tmp_path, stub_advance):
    """分析未回直接确认终筛:空 manual_drop → 建最小信封(feature_stats=[],user_confirmed=True)"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "final_var_select")
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "final_var_select", "decisions": {"manual_drop": []}})
    assert resp.status_code == 200
    _wait_bg(rid)
    env = json.loads((tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_final_var_select.json").read_text(encoding="utf-8"))
    assert {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"} <= set(env)
    assert env["step"] == "final_var_select" and env["status"] == "success"
    assert env["results"] == {"feature_stats": [], "user_confirmed": True}


def test_final_confirm_without_analysis_nonempty_drop_400(client, tmp_path, stub_advance):
    """分析未回时非空 manual_drop 无法校验归属 → 400,信封不建"""
    rid = client.post("/api/runs").json()["run_id"]
    _prefix(tmp_path, rid, "final_var_select")
    resp = client.post(f"/api/runs/{rid}/confirm",
                       json={"step": "final_var_select", "decisions": {"manual_drop": ["a"]}})
    assert resp.status_code == 400
    assert not (tmp_path / "runs" / rid / "artifacts" / f"{rid}_analysis_final_var_select.json").exists()


def test_analysis_endpoint_gates(client, tmp_path):
    """/analysis 门控:非 paused → 409;非筛选步 → 400;已确认(分析信封存在)→ 409"""
    rid = client.post("/api/runs").json()["run_id"]
    # 非 paused(空 run 定位 pending data_peek)→ 409
    assert client.post(f"/api/runs/{rid}/analysis", json={"step": "fst_var_select"}).status_code == 409
    # 非筛选步 → 400
    assert client.post(f"/api/runs/{rid}/analysis", json={"step": "data_peek"}).status_code == 400
    # 初筛已确认(analysis 信封存在且 waterfall 已写回,定位 pending correlation_cluster)→ 409
    _prefix(tmp_path, rid, "correlation_cluster")
    assert client.post(f"/api/runs/{rid}/analysis", json={"step": "fst_var_select"}).status_code == 409