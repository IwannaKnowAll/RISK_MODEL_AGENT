# -*- coding: utf-8 -*-
# tests/test_column_role_infer.py — 列角色推断(column_role_infer)真实实现单测
# fake LLM monkeypatch agents.llm_client.call_llm,不发真实网络请求;prompt 模板取自 default_config.json 单一事实源
import json
from pathlib import Path

from conftest import ROOT, RUN

TEMPLATE = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))["prompts"]["column_role_infer"]


def _data_cfg():
    return {"dict_file": "data/dict.csv", "dict_name_col": "name", "dict_desc_col": "desc",
            "target_col": "label", "month_col": "month",
            "x_join_x_keys": ["TEST_ID_COL"], "y_join_x_keys": ["TEST_ID_COL", "DS_COL"]}


def _peek_env(envelope, x_cols=("test_id", "f001", "mystery"), y_cols=("test_id", "label", "month", "extra")):
    envelope("data_peek", {
        "synth_X1": {"path": "data/synth_X1.csv", "columns": list(x_cols)},
        "synth_Y": {"path": "data/synth_Y.csv", "columns": list(y_cols)},
    })


def _write_dict(sandbox):
    (sandbox / "data").mkdir(exist_ok=True)
    (sandbox / "data" / "dict.csv").write_text("name,desc\nf001,指标一\n", encoding="utf-8")


def _call(**extra):
    from agents.preprocess_agent import PreprocessAgent
    p = {"step": "column_role_infer", "run_id": RUN, "data_y": "synth_Y"}
    p.update(extra)
    return json.loads(PreprocessAgent().call(p))


def _env(resp):
    return json.loads(Path(resp["out"]).read_text(encoding="utf-8"))


def _roles(resp):
    return {(r["file_key"], r["column"]): r for r in _env(resp)["results"]["column_roles"]}


def _fake_llm(monkeypatch, replies):
    """按序返回 replies 文本;记录调用次数与 messages 供断言"""
    calls = []

    def fake(messages, **kwargs):  # 兼容 run_id/category/node 归属 kwargs
        calls.append(messages)
        return replies[min(len(calls) - 1, len(replies) - 1)]

    monkeypatch.setattr("agents.llm_client.call_llm", fake)
    return calls


LLM_OK = json.dumps([
    {"file_key": "synth_X1", "column": "mystery", "role": "feature", "basis": "语义推断为指标"},
    {"file_key": "synth_Y", "column": "extra", "role": "exclude", "basis": "非法输出测试"},
], ensure_ascii=False)


def test_data_peek_bad_input_invalid_param(sandbox, cfg):
    """协议4.5:data_peek 直调 input 类型非法(数字/含非字符串或占位元素的 list)
    → invalid_param 失败信封,不得混入 subprocess 命令裸抛 TypeError"""
    cfg()
    from agents.preprocess_agent import PreprocessAgent
    for bad in (3, ["data/a.csv", 3], ["data/a.csv", "<文件路径>"]):
        r = json.loads(PreprocessAgent().call({"step": "data_peek", "run_id": RUN, "input": bad}))
        assert r["status"] == "error" and r["exit_code"] == 2
        env = _env(r)
        assert env["error"]["code"] == "invalid_param"
        assert "路径字符串或路径字符串列表" in env["error"]["message"]


def test_auto_infer_and_config_writeback(sandbox, cfg, envelope, monkeypatch):
    """通路1:确定性覆盖 + LLM 兜底 + suspect 标记 + config 回写"""
    _write_dict(sandbox)
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    calls = _fake_llm(monkeypatch, [LLM_OK])
    resp = _call()
    assert resp["exit_code"] == 0 and resp["status"] == "success"
    assert len(calls) == 1
    roles = _roles(resp)
    # 确定性:规范名命中 + 连接键组合枚举
    assert roles[("synth_X1", "test_id")]["role"] == "test_id"
    assert roles[("synth_X1", "test_id")]["new_name"] == "TEST_ID_COL"
    assert roles[("synth_X1", "test_id")]["join_key"] == "x_join_x+y_join_x"
    # 字典成员 → feature,不 suspect
    assert roles[("synth_X1", "f001")]["role"] == "feature"
    assert roles[("synth_X1", "f001")]["suspect"] is False
    # LLM 推断 + 字典缺失 → suspect
    assert roles[("synth_X1", "mystery")]["role"] == "feature"
    assert roles[("synth_X1", "mystery")]["suspect"] is True
    # config target_col/month_col 命中(仅 Y)
    assert roles[("synth_Y", "label")]["role"] == "target"
    assert roles[("synth_Y", "month")]["role"] == "month"
    # LLM 输出 exclude 非法 → Y 兜底 target
    assert roles[("synth_Y", "extra")]["role"] == "target"
    assert roles[("synth_Y", "extra")]["join_key"] == "not_key"
    env = _env(resp)
    assert env["results"]["phase"] == "roles_pending" and env["results"]["user_confirmed"] is False
    assert resp["summary"] == {"files": 2, "columns": 7, "features": 2}
    # 输入登记:按 peek 路径回写 run 级 config
    c = json.loads(Path(f"runs/{RUN}/config.json").read_text(encoding="utf-8"))
    assert c["data"]["data_x"] == ["data/synth_X1.csv"] and c["data"]["data_y"] == "data/synth_Y.csv"


def test_missing_data_y(sandbox, cfg, envelope):
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    resp = _call(data_y=None)
    assert resp["exit_code"] == 2
    env = _env(resp)
    assert env["status"] == "error" and env["error"]["code"] == "missing_param"
    assert "synth_Y" in env["error"]["hint"]


def test_unknown_file_key(sandbox, cfg, envelope):
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    resp = _call(data_y="nope")
    assert resp["exit_code"] == 2
    assert _env(resp)["error"]["code"] == "invalid_param"


def test_upstream_peek_missing(sandbox, cfg):
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    resp = _call()
    assert resp["exit_code"] == 2
    assert _env(resp)["status"] == "error"


def test_llm_parse_fail_retries_exhausted(sandbox, cfg, envelope, monkeypatch):
    """解析失败重试 ≤ max_retries,重试尽 → business_error"""
    _write_dict(sandbox)
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE}, max_retries=1)
    calls = _fake_llm(monkeypatch, ["抱歉,我不知道"])
    resp = _call()
    assert resp["exit_code"] == 2 and len(calls) == 2  # 首调 + 1 次重试
    assert _env(resp)["error"]["code"] == "business_error"


def test_llm_retry_success_with_fence(sandbox, cfg, envelope, monkeypatch):
    """首次非法第二次成功;容忍代码围栏包裹"""
    _write_dict(sandbox)
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE}, max_retries=1)
    calls = _fake_llm(monkeypatch, ["不是JSON", f"```json\n{LLM_OK}\n```"])
    resp = _call()
    assert resp["exit_code"] == 0 and len(calls) == 2
    assert _roles(resp)[("synth_X1", "mystery")]["basis"] == "语义推断为指标"


def test_manual_mode_empty_roles(sandbox, cfg, envelope, monkeypatch):
    """通路2:role=null 空表,不调 LLM"""
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})

    def boom(messages):
        raise AssertionError("manual 通路不应调用 LLM")

    monkeypatch.setattr("agents.llm_client.call_llm", boom)
    resp = _call(mode="manual")
    assert resp["exit_code"] == 0
    roles = _env(resp)["results"]["column_roles"]
    assert len(roles) == 7 and all(r["role"] is None for r in roles)


def test_key_matrix_auto(sandbox, cfg, envelope, monkeypatch):
    """key_matrix 由角色表确定性派生:X1 有 test_id+mobile,Y 有 test_id+ds,其余键 false"""
    _write_dict(sandbox)
    _peek_env(envelope, x_cols=("test_id", "mobile", "f001"), y_cols=("test_id", "ds", "label", "month"))
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})

    def boom(messages):
        raise AssertionError("全确定性覆盖不应调用 LLM")

    monkeypatch.setattr("agents.llm_client.call_llm", boom)
    resp = _call()
    assert resp["exit_code"] == 0
    assert _env(resp)["results"]["key_matrix"] == {
        "synth_X1": {"test_id": True, "id_number": False, "mobile": True, "ds": False},
        "synth_Y": {"test_id": True, "id_number": False, "mobile": False, "ds": True}}


def test_key_matrix_manual_all_false(sandbox, cfg, envelope):
    """通路2 role=null → key_matrix 全 false(待用户人工指定)"""
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    resp = _call(mode="manual")
    assert resp["exit_code"] == 0
    km = _env(resp)["results"]["key_matrix"]
    assert set(km) == {"synth_X1", "synth_Y"}
    assert all(v is False for m in km.values() for v in m.values())


def test_dict_file_missing_invalid_data(sandbox, cfg, envelope):
    """配置了字典列名但文件不存在 → invalid_data 退出码 4"""
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    resp = _call()
    assert resp["exit_code"] == 4
    assert _env(resp)["status"] == "invalid_data"


def test_history_injected_into_prompt(sandbox, cfg, envelope, monkeypatch):
    """跨 run 历史确认记录注入 prompt;当前 run 与非 confirmed 记录排除"""
    from tools.common.artifact import write_artifact
    _write_dict(sandbox)
    _peek_env(envelope)
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})
    write_artifact("20250101_000000", "column_role_infer", "tests/manual", params={}, status="success",
                   results={"user_confirmed": True, "column_roles": [
                       {"column": "old_col", "role": "id_number", "new_name": "id_number"}]})
    write_artifact("20250102_000000", "column_role_infer", "tests/manual", params={}, status="success",
                   results={"user_confirmed": False, "column_roles": [
                       {"column": "unconfirmed_col", "role": "feature", "new_name": "unconfirmed_col"}]})
    calls = _fake_llm(monkeypatch, [LLM_OK])
    assert _call()["exit_code"] == 0
    prompt = calls[0][0]["content"]
    assert "old_col" in prompt and "id_number" in prompt
    assert "unconfirmed_col" not in prompt


def test_no_pending_skips_llm(sandbox, cfg, envelope, monkeypatch):
    """全部列确定性覆盖 → 跳过 LLM"""
    _write_dict(sandbox)
    _peek_env(envelope, x_cols=("test_id", "f001"), y_cols=("test_id", "label", "month"))
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})

    def boom(messages):
        raise AssertionError("无 pending 列不应调用 LLM")

    monkeypatch.setattr("agents.llm_client.call_llm", boom)
    resp = _call()
    assert resp["exit_code"] == 0
    assert resp["summary"] == {"files": 2, "columns": 5, "features": 1}


def test_locked_role_col_names(sandbox, cfg, envelope, monkeypatch):
    """B3:非 feature/exclude 角色新列名锁定 {ROLE}_COL 全大写,feature 保留原始列名"""
    _write_dict(sandbox)
    _peek_env(envelope, x_cols=("mobile", "f001"), y_cols=("ds", "label", "month"))
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})

    def boom(messages):
        raise AssertionError("全确定性不应调 LLM")

    monkeypatch.setattr("agents.llm_client.call_llm", boom)
    resp = _call()
    assert resp["exit_code"] == 0
    roles = _roles(resp)
    assert roles[("synth_X1", "mobile")]["new_name"] == "MOBILE_COL"
    assert roles[("synth_X1", "f001")]["new_name"] == "f001"
    assert roles[("synth_Y", "ds")]["new_name"] == "DS_COL"
    assert roles[("synth_Y", "label")]["new_name"] == "TARGET_COL"
    assert roles[("synth_Y", "month")]["new_name"] == "MONTH_COL"


def test_y_row_no_x_join_x(sandbox, cfg, envelope, monkeypatch):
    """B2:data_y 行禁 x_join_x——Y 表 test_id 仅标 y_join_x,X 表仍组合键"""
    _write_dict(sandbox)
    _peek_env(envelope, x_cols=("test_id", "f001"), y_cols=("test_id", "label", "month"))
    cfg(data=_data_cfg(), prompts={"column_role_infer": TEMPLATE})

    def boom(messages):
        raise AssertionError("全确定性不应调 LLM")

    monkeypatch.setattr("agents.llm_client.call_llm", boom)
    resp = _call()
    assert resp["exit_code"] == 0
    roles = _roles(resp)
    assert roles[("synth_Y", "test_id")]["join_key"] == "y_join_x"
    assert roles[("synth_X1", "test_id")]["join_key"] == "x_join_x+y_join_x"