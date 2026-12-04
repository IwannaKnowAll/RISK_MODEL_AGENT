# -*- coding: utf-8 -*-
# tests/test_l2_real_workflow.py — L2 真实全链路集成测试(mock_mode=false,AGENTS.md 8.1)
# 1000 行合成数据(固定 seed,6 个月份),真实工具执行 WORKFLOW 全部 18 步;
# 唯一 LLM 节点(列角色推断的 cust_no 语义推断)以测试桩替换,零真实网络。
# 断言取结构性(17 artifact、信封 schema、特征数单调不增、模型/报告产物),
# 不断言具体特征集合与统计数值(真实统计结果随数据分布,与 mock 版不同)。
import json
from pathlib import Path

from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import WORKFLOW, advance
from conftest import ROOT, RUN

CFG = f"config/runs/{RUN}.json"
ENVELOPE_KEYS = {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"}
FEATURES = {f"f0_{i:02d}" for i in range(1, 5)} | {f"score_{i:02d}" for i in range(1, 5)} | {f"noise_{i:02d}" for i in range(1, 5)}


def _env_path(step):
    return Path("artifacts") / f"{RUN}_{step}.json"


def _read_env(step):
    return json.loads(_env_path(step).read_text(encoding="utf-8"))


def _confirm(step, **extra_results):
    """模拟用户决策确认:信封 results.user_confirmed 写回 true"""
    env = _read_env(step)
    env["results"]["user_confirmed"] = True
    env["results"].update(extra_results)
    _env_path(step).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


def _update_cfg(**data_updates):
    """模拟确认后写 run 级 config(列名映射/连接键/索引列)"""
    p = Path(CFG)
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg["data"].update(data_updates)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def test_l2_real_end_to_end(sandbox, monkeypatch):
    """真实全链路:data_peek 逐文件 → 三决策步确认 → done,17 artifact + 模型/报告文件"""
    # LLM 测试桩:cust_no 非规范名走 pending→LLM,桩返回 test_id 角色,零真实网络
    stub_rows = [{"file_key": fk, "column": "cust_no", "role": "test_id", "basis": "测试桩"}
                 for fk in ("synth_X1", "synth_X2", "synth_Y")]
    monkeypatch.setattr("agents.llm_client.call_llm", lambda messages: json.dumps(stub_rows, ensure_ascii=False))

    # 起 run:default_config 全量复制,mock_mode=false 真实计算;字典列名配置使 12 特征走确定性覆盖
    from tools.mocks.gen_synth_data import generate
    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = False
    cfg["tool_timeout_seconds"] = 120
    cfg["search"]["n_trials"] = 6  # run 级调小寻参规模,控制门禁耗时
    cfg["data"]["dict_file"] = paths["dict_file"]
    cfg["data"]["dict_name_col"] = "name"
    cfg["data"]["dict_desc_col"] = "desc"
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 数据窥探(data_peek):一次一文件,字典不窥探
    agent = TOOL_REGISTRY["preprocess_agent"]()
    for path in paths["data_x"] + [paths["data_y"]]:
        status = json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": RUN, "config": CFG, "input": path}, ensure_ascii=False)))
        assert status["status"] == "success"

    # 推进至列角色推断(column_role_infer)决策暂停:字典覆盖 12 特征 + 桩推断 cust_no
    r = advance(RUN, config=CFG, step_params={"column_role_infer": {"data_y": "synth_Y"}})
    assert r["state"] == "paused" and r["step"] == "column_role_infer"
    assert r["results"]["phase"] == "roles_pending" and r["results"]["user_confirmed"] is False
    assert r["summary"]["features"] == 12
    roles = {(x["file_key"], x["column"]): x["role"] for x in r["results"]["column_roles"]}
    assert all(roles[(fk, "cust_no")] == "test_id" for fk in ("synth_X1", "synth_X2", "synth_Y"))
    assert roles[("synth_Y", "label")] == "target" and roles[("synth_Y", "month")] == "month"
    # 模拟确认:角色卡写回 + run 级 config 登记映射与连接键
    _confirm("column_role_infer", phase="confirmed")
    _update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])

    # 推进至指标终筛(final_var_select)决策暂停:真实统计筛选,只断言结构性
    r = advance(RUN, config=CFG)
    assert r["state"] == "paused" and r["step"] == "final_var_select"
    selected = r["results"]["selected"]
    assert selected and set(selected) <= FEATURES
    _confirm("final_var_select")

    # 推进至超参挑选(hyperparam_choose)决策暂停:真实寻参 6 trial,纯确定性排序
    r = advance(RUN, config=CFG)
    assert r["state"] == "paused" and r["step"] == "hyperparam_choose"
    assert r["results"]["chosen_params"] and isinstance(r["results"]["trial_id"], int)
    _confirm("hyperparam_choose")

    # 推进至全流程完成
    r = advance(RUN, config=CFG)
    assert r["state"] == "done"

    # 断言 1:artifact 全生成(18 步减规则初筛 fst_var_select 无自身信封 = 17)
    files = sorted(Path("artifacts").glob(f"{RUN}_*.json"))
    assert len(files) == 17
    assert {f.stem.removeprefix(f"{RUN}_") for f in files} == {s["step"] for s in WORKFLOW} - {"fst_var_select"}

    # 断言 2:信封 schema 合法(协议 5.2 字段齐全,run_id/step 与文件名一致,全 success)
    for f in files:
        env = json.loads(f.read_text(encoding="utf-8"))
        assert ENVELOPE_KEYS <= set(env)
        assert env["run_id"] == RUN and env["status"] == "success"
        assert env["step"] == f.stem.removeprefix(f"{RUN}_")

    # 断言 3:上下游特征数单调不增(真实统计,不断言具体数值)
    n_join = _read_env("data_join")["results"]["n_features"]
    waterfall = _read_env("stat_wide_merge")["results"]["waterfall"]
    n_screen = waterfall[-1]["remaining_count"]
    n_select = len(_read_env("final_var_select")["results"]["selected"])
    assert n_join == 12
    assert n_join >= n_screen >= n_select >= 1

    # 断言 4:清洗/宽表 csv、模型文件与报告产物
    assert (Path("data") / f"{RUN}_joined.csv").exists()
    assert (Path("data") / f"{RUN}_stat_wide.csv").exists()
    assert (Path("models") / f"{RUN}_model.txt").exists()
    assert _read_env("model_train_eval")["results"]["bin_tables"]
    fr = _read_env("final_report")["results"]
    assert fr["xlsx_path"] == f"reports/{RUN}_final_report.xlsx"
    assert (Path("reports") / f"{RUN}_final_report.xlsx").exists()
    assert fr["sheets"] == ["参数与特征", "指标总览", "LIFT", "PSI", "分箱排序", "分布统计", "score_psi"]

    # 断言 5:全程无失败信封
    assert not Path("errors").exists() or not list(Path("errors").glob("*.json"))