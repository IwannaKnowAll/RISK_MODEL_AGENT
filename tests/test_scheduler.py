# -*- coding: utf-8 -*-
# tests/test_scheduler.py — scheduler 调度层单测:定位/决策暂停恢复/fst_var_select 特判/推进停止/入口一致性
import json
from pathlib import Path

import pytest

from agents import scheduler
from agents.scheduler import WORKFLOW, advance, locate_next
from conftest import RUN


def test_locate_empty_run(envelope):
    """空 run:首个待执行为数据窥探(data_peek)"""
    loc = locate_next(RUN)
    assert loc == {"state": "pending", "step": "data_peek", "agent": "preprocess_agent", "decision": False}


def test_locate_progress(envelope):
    """预置前两步信封(决策步已确认)+清洗前置分析已确认:定位到拼表前清洗(pre_join_clean)"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": True})
    envelope("analysis_pre_join_clean", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "pre_join_clean"


def test_decision_pause_and_resume(envelope):
    """决策步 success 但 user_confirmed=false → paused;写回 true → 继续推进(断点恢复同源)"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "column_role_infer"
    envelope("column_role_infer", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "pre_join_clean"
    assert loc["analysis_pending"] is True  # 清洗前置分析异步辅助,确认卡立即产出


def test_pre_join_clean_pre_gate(envelope):
    """拼表前清洗(pre_join_clean)前置门:分析信封缺失 → paused+analysis_pending(分析异步辅助);
    user_confirmed=false → paused;true → 路由预处理 Agent;
    执行后工具信封 user_confirmed 恒 False 也不再判暂停(门控在分析信封)"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "pre_join_clean" and loc["agent"] == "preprocess_agent"
    assert loc["analysis_pending"] is True
    envelope("analysis_pre_join_clean", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "pre_join_clean"
    envelope("analysis_pre_join_clean", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "pre_join_clean" and loc["agent"] == "preprocess_agent"
    envelope("pre_join_clean", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "data_join"


def test_fst_var_select_special_case(envelope):
    """规则初筛(fst_var_select)无自身信封:stat_wide_merge 信封含 waterfall 视为已完成;
    前置门:分析信封缺失 → paused+analysis_pending(分析异步辅助);user_confirmed=false → paused;true → 路由筛选 Agent"""
    for step in ("data_peek", "column_role_infer", "pre_join_clean", "data_join",
                 "missing_single_stats", "iv_decay_stats", "psi_stats"):
        res = {"user_confirmed": True}
        if step == "data_join":
            res["phase"] = "joined"  # data_join 特判:phase=joined 才算完成
        envelope(step, res)
    envelope("stat_wide_merge", {})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "fst_var_select" and loc["agent"] == "screen_agent"
    assert loc["analysis_pending"] is True
    envelope("analysis_fst_var_select", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "fst_var_select"
    envelope("analysis_fst_var_select", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "fst_var_select" and loc["agent"] == "screen_agent"
    envelope("stat_wide_merge", {"waterfall": []})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "correlation_cluster"


def _fill_to_final(envelope):
    """预置信封至统计量宽表补齐(stat_wide_complete)完成,终筛待执行"""
    for step in ("data_peek", "column_role_infer", "pre_join_clean", "data_join",
                 "missing_single_stats", "iv_decay_stats", "psi_stats"):
        res = {"user_confirmed": True}
        if step == "data_join":
            res["phase"] = "joined"
        envelope(step, res)
    envelope("stat_wide_merge", {"waterfall": []})  # waterfall 存在 → 初筛已完成
    envelope("correlation_cluster")
    envelope("pre_model_importance")
    envelope("stat_wide_complete")


def test_final_var_select_pre_gate(envelope):
    """指标终筛(final_var_select)前置门:分析信封缺失 → paused+analysis_pending(分析异步辅助);
    user_confirmed=false → paused;true → 路由筛选 Agent;
    执行后工具信封 user_confirmed 恒 False 也不再判暂停(门控在分析信封)"""
    _fill_to_final(envelope)
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "final_var_select" and loc["agent"] == "screen_agent"
    assert loc["analysis_pending"] is True
    envelope("analysis_final_var_select", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "final_var_select"
    envelope("analysis_final_var_select", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "final_var_select" and loc["agent"] == "screen_agent"
    envelope("final_var_select", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "bayes_search"


def test_data_join_precheck_pending_not_done(envelope):
    """data_join 特判:precheck_pending 信封不算完成(仍定位 data_join),joined 才算完成"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": True})
    envelope("pre_join_clean")
    envelope("data_join", {"phase": "precheck_pending"})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "data_join"
    envelope("data_join", {"phase": "joined"})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "missing_single_stats"


def test_locate_all_done(envelope):
    """19 步全完成(fst_var_select 由 waterfall 特判)→ done"""
    for s in WORKFLOW:
        if s["step"] == "fst_var_select":
            continue
        results = {"user_confirmed": True} if s["decision"] else {}
        if s["step"] == "stat_wide_merge":
            results["waterfall"] = []
        if s["step"] == "data_join":
            results["phase"] = "joined"  # data_join 特判:phase=joined 才算完成
        envelope(s["step"], results)
    assert locate_next(RUN) == {"state": "done"}


def test_advance_stops_on_failure(envelope, cfg):
    """推进遇失败步骤(column_role_infer 缺 data_y):stopped/error/exit 2,不裸崩,error.hint 供 LLM 解读"""
    cfg()  # run 级 config 起 run 必建;column_role_infer 需读 mock_mode 开关
    envelope("data_peek")
    r = advance(RUN, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "column_role_infer"
    assert r["status"] == "error" and r["exit_code"] == 2
    assert r["error"]["code"] == "missing_param" and r["error"]["hint"]
    assert len(r["executed"]) == 1


def test_advance_paused_no_execution(envelope):
    """定位即暂停:advance 不执行任何步骤,原样返回 paused"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": False})
    r = advance(RUN)
    assert r["state"] == "paused" and r["step"] == "column_role_infer" and r["executed"] == []


def test_advance_done_noop(sandbox, envelope):
    """done 空转:19 步全完成后 advance 两次均返回 done 且 executed==[],artifacts 全部文件字节不变"""
    for s in WORKFLOW:
        if s["step"] == "fst_var_select":
            continue
        results = {"user_confirmed": True} if s["decision"] else {}
        if s["step"] == "stat_wide_merge":
            results["waterfall"] = []
        if s["step"] == "data_join":
            results["phase"] = "joined"  # data_join 特判:phase=joined 才算完成
        envelope(s["step"], results)
    before = {p.name: p.read_bytes() for p in (sandbox / "runs" / RUN / "artifacts").iterdir()}
    r1 = advance(RUN)
    r2 = advance(RUN)
    assert r1 == r2 == {"state": "done", "executed": []}
    assert {p.name: p.read_bytes() for p in (sandbox / "runs" / RUN / "artifacts").iterdir()} == before


def test_dispatch_gate_blocks_decision_step(envelope, cfg):
    """执行前调度确认门:下一步为决策步且未放行 → await_dispatch,信封未生成、executed==[];
    放行后执行该决策步(缺 data_y 业务失败,证明门已放行)"""
    cfg()
    envelope("data_peek")
    r = advance(RUN)
    assert r["state"] == "await_dispatch" and r["step"] == "column_role_infer"
    assert r["executed"] == [] and r["summary"] == {}
    assert not Path("runs", RUN, "artifacts", f"{RUN}_column_role_infer.json").exists()
    assert not Path("runs", RUN, "errors", f"{RUN}_column_role_infer.json").exists()
    r = advance(RUN, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "column_role_infer"


def test_dispatch_gate_fst_route(envelope, cfg):
    """fst_var_select 前置分析不再经调度门:分析信封缺失未放行也返 paused+analysis_pending;
    已确认后受全步骤调度门:未放行 → await_dispatch;放行后执行初筛(无真实数据业务失败,证明门已放行)"""
    cfg()
    for step in ("data_peek", "column_role_infer", "pre_join_clean", "data_join",
                 "missing_single_stats", "iv_decay_stats", "psi_stats"):
        res = {"user_confirmed": True}
        if step == "data_join":
            res["phase"] = "joined"  # data_join 特判:phase=joined 才算完成
        envelope(step, res)
    envelope("stat_wide_merge", {})
    # 分析信封缺失:不受调度门,未放行也返 paused+analysis_pending(确认卡立即产出)
    r = advance(RUN)
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["executed"] == []
    assert r["analysis_pending"] is True and r["agent"] == "screen_agent"
    envelope("analysis_fst_var_select", {"user_confirmed": True})
    r = advance(RUN)
    assert r["state"] == "await_dispatch" and r["step"] == "fst_var_select" and r["executed"] == []
    r = advance(RUN, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "fst_var_select"


def test_dispatch_gate_final_route(envelope, cfg):
    """final_var_select 前置分析不再经调度门:分析信封缺失未放行也返 paused+analysis_pending;
    已确认后受全步骤调度门:未放行 → await_dispatch;放行后执行终筛(无真实数据业务失败,证明门已放行)"""
    cfg()
    _fill_to_final(envelope)
    # 分析信封缺失:不受调度门,未放行也返 paused+analysis_pending(确认卡立即产出)
    r = advance(RUN)
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["executed"] == []
    assert r["analysis_pending"] is True and r["agent"] == "screen_agent"
    envelope("analysis_final_var_select", {"user_confirmed": True})
    r = advance(RUN)
    assert r["state"] == "await_dispatch" and r["step"] == "final_var_select" and r["executed"] == []
    r = advance(RUN, dispatch_approved=True)
    assert r["state"] == "stopped" and r["step"] == "final_var_select"


def _stub_stats(monkeypatch, fail_step=None):
    """统计 Agent 打桩:写成功信封返状态行(豁免链单测隔离真实计算);
    fail_step 指定步落失败信封返 error/exit 2"""
    from agents.stats_agent import StatsAgent
    from tools.common.artifact import write_artifact

    def fake(self, params, **kw):
        p = json.loads(params) if isinstance(params, str) else params
        step = p["step"]
        if step == fail_step:
            out = write_artifact(RUN, step, "tests/stub", params={}, status="error",
                                 error={"code": "business_error", "message": "stub失败", "hint": "重试"})
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2},
                              ensure_ascii=False)
        out = write_artifact(RUN, step, "tests/stub", params={}, status="success",
                             results={}, summary={"stub": step})
        return json.dumps({"out": out, "status": "success", "summary": {"stub": step}, "exit_code": 0},
                          ensure_ascii=False)
    monkeypatch.setattr(StatsAgent, "call", fake)


def _fill_to_join(envelope):
    """预置信封至宽表连接(data_join)完成,统计步待执行"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": True})
    envelope("pre_join_clean")
    envelope("data_join", {"phase": "joined"})


def test_exempt_stats_chain_no_release(envelope, monkeypatch):
    """统计步调度豁免:未放行也执行,4 统计步同一次 advance 连续完成,
    停于 fst_var_select paused+analysis_pending(前置分析异步辅助,不经调度门),分析信封不生成"""
    _stub_stats(monkeypatch)
    _fill_to_join(envelope)
    r = advance(RUN)
    assert [e["step"] for e in r["executed"]] == [
        "missing_single_stats", "iv_decay_stats", "psi_stats", "stat_wide_merge"]
    assert r["state"] == "paused" and r["step"] == "fst_var_select" and r["analysis_pending"] is True
    assert r["agent"] == "screen_agent"
    assert r["summary"] == {}
    for e in r["executed"]:
        assert Path("runs", RUN, "artifacts", f"{RUN}_{e['step']}.json").exists()
    assert not Path("runs", RUN, "artifacts", f"{RUN}_analysis_fst_var_select.json").exists()


def test_exempt_chain_after_fst_confirm(envelope, monkeypatch):
    """初筛确认后:放行执行筛选(非豁免,消耗放行)+3 豁免统计步连续执行,
    停于终筛 paused+analysis_pending;再次未放行调用 executed==[](分析不经调度门)"""
    from agents.screen_agent import ScreenAgent
    _stub_stats(monkeypatch)
    _fill_to_join(envelope)
    envelope("missing_single_stats")
    envelope("iv_decay_stats")
    envelope("psi_stats")
    envelope("stat_wide_merge", {})
    envelope("analysis_fst_var_select", {"user_confirmed": True})

    def fake_screen(self, params, **kw):
        # 筛选完成口径:waterfall 写回 stat_wide_merge 信封(AGENTS 2.4 特判)
        env_path = Path("runs", RUN, "artifacts", f"{RUN}_stat_wide_merge.json")
        env = json.loads(env_path.read_text(encoding="utf-8"))
        env["results"]["waterfall"] = []
        env_path.write_text(json.dumps(env, ensure_ascii=False), encoding="utf-8")
        return json.dumps({"out": str(env_path), "status": "success",
                           "summary": {"stub": "fst_var_select"}, "exit_code": 0}, ensure_ascii=False)
    monkeypatch.setattr(ScreenAgent, "call", fake_screen)

    r = advance(RUN, dispatch_approved=True)
    assert [e["step"] for e in r["executed"]] == [
        "fst_var_select", "correlation_cluster", "pre_model_importance", "stat_wide_complete"]
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    assert r["agent"] == "screen_agent"
    r2 = advance(RUN)
    assert r2["state"] == "paused" and r2["step"] == "final_var_select" and r2["executed"] == []
    assert r2["analysis_pending"] is True


def test_exempt_chain_stops_on_failure(envelope, monkeypatch):
    """豁免链中失败即停:iv_decay_stats 失败 → stopped,executed 含已成功步与失败步,
    下游 psi_stats 信封不生成"""
    _stub_stats(monkeypatch, fail_step="iv_decay_stats")
    _fill_to_join(envelope)
    r = advance(RUN)
    assert r["state"] == "stopped" and r["step"] == "iv_decay_stats"
    assert [e["step"] for e in r["executed"]] == ["missing_single_stats", "iv_decay_stats"]
    assert r["error"]["code"] == "business_error"
    assert not Path("runs", RUN, "artifacts", f"{RUN}_psi_stats.json").exists()


def test_exempt_route_analysis_not_exempt(envelope, monkeypatch):
    """前置分析不经调度门:终筛分析信封缺失且未放行 → paused+analysis_pending,零执行,分析信封不生成"""
    _stub_stats(monkeypatch)
    _fill_to_final(envelope)
    r = advance(RUN)
    assert r["state"] == "paused" and r["step"] == "final_var_select" and r["analysis_pending"] is True
    assert r["agent"] == "screen_agent" and r["executed"] == []
    assert not Path("runs", RUN, "artifacts", f"{RUN}_analysis_final_var_select.json").exists()


def _write_csv(sandbox, name, text="a,b\n1,2\n3,4\n"):
    """沙箱合成 csv(AGENTS 8.2),返回相对路径供 data_peek 入参"""
    d = sandbox / "data"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return f"data/{name}"


def test_dispatch_gate_blocks_non_decision_step(sandbox, cfg):
    """重现缺陷:data_peek 为非决策步,未放行也须停(await_dispatch),不得自动流转执行"""
    cfg()
    inp = _write_csv(sandbox, "a.csv")
    r = advance(RUN, step_params={"data_peek": {"input": inp}})
    assert r["state"] == "await_dispatch" and r["step"] == "data_peek"
    assert r["executed"] == []
    assert not Path("runs", RUN, "artifacts", f"{RUN}_data_peek.json").exists()


@pytest.mark.parametrize("bad", ["<文件路径>", "", "   "])
def test_advance_bad_value_counts_missing(sandbox, cfg, bad):
    """重现缺陷:占位形态/空串入参(LLM 编造值)视同缺键 → need_params,
    不得过门直调工具落失败信封"""
    cfg()
    r = advance(RUN, step_params={"data_peek": {"input": bad}},
                dispatch_approved=True, required_params={"data_peek": ["input"]})
    assert r["state"] == "need_params" and r["missing_params"] == ["input"]
    assert r["executed"] == []
    assert not Path("runs", RUN, "errors", f"{RUN}_data_peek.json").exists()
    assert not Path("runs", RUN, "artifacts", f"{RUN}_data_peek.json").exists()


def test_advance_list_input_batch_executes(sandbox, cfg):
    """input 为路径 list:类型门放行,一次放行批量执行全部文件,
    单步即停,信封按 file_key 合并全部文件"""
    cfg()
    a = _write_csv(sandbox, "a.csv")
    b = _write_csv(sandbox, "b.csv", "c,d\n5,6\n")
    r = advance(RUN, step_params={"data_peek": {"input": [a, b]}},
                dispatch_approved=True, required_params={"data_peek": ["input"]})
    assert len(r["executed"]) == 1 and r["executed"][0]["step"] == "data_peek"
    assert r["executed"][0]["status"] == "success"
    assert r["state"] == "await_dispatch" and r["step"] == "column_role_infer"
    env = json.loads(Path("runs", RUN, "artifacts", f"{RUN}_data_peek.json").read_text(encoding="utf-8"))
    assert set(env["results"]) == {"a", "b"}
    assert env["summary"]["peeked"] == ["a", "b"] and env["summary"]["failed"] == []
    assert not Path("runs", RUN, "errors", f"{RUN}_data_peek.json").exists()


def test_advance_single_step_stops_after_success(sandbox, cfg):
    """单步语义:放行后仅执行数据窥探(data_peek)一步即停,
    返回下一步列角色推断(column_role_infer)的 await_dispatch,其信封不得生成"""
    cfg()
    inp = _write_csv(sandbox, "a.csv")
    r = advance(RUN, step_params={"data_peek": {"input": inp}}, dispatch_approved=True)
    assert len(r["executed"]) == 1 and r["executed"][0]["step"] == "data_peek"
    assert r["state"] == "await_dispatch" and r["step"] == "column_role_infer"
    assert r["summary"] == r["executed"][0]["summary"]
    assert Path("runs", RUN, "artifacts", f"{RUN}_data_peek.json").exists()
    assert not Path("runs", RUN, "artifacts", f"{RUN}_column_role_infer.json").exists()
    assert not Path("runs", RUN, "errors", f"{RUN}_column_role_infer.json").exists()


def test_data_peek_reentry_merges_new_file(sandbox, cfg):
    """data_peek 可重入:信封已存在时,本轮新登记 input + rerun_step 强制重执行,
    按 file_key 合并多文件;未带 rerun_step 的普通调用不重执行"""
    cfg()
    a = _write_csv(sandbox, "a.csv")
    b = _write_csv(sandbox, "b.csv", "c,d\n5,6\n")
    r1 = advance(RUN, step_params={"data_peek": {"input": a}}, dispatch_approved=True)
    assert r1["executed"][0]["step"] == "data_peek"
    # 二次登记但未放行:停在下一步调度门,信封不重执行
    r_mid = advance(RUN, step_params={"data_peek": {"input": b}})
    assert r_mid["state"] == "await_dispatch" and r_mid["step"] == "column_role_infer"
    env_path = Path("runs", RUN, "artifacts", f"{RUN}_data_peek.json")
    assert set(json.loads(env_path.read_text(encoding="utf-8"))["results"]) == {"a"}
    # 放行 + rerun_step:真实重执行,合并 a/b 两文件
    r2 = advance(RUN, step_params={"data_peek": {"input": b}},
                 dispatch_approved=True, rerun_step="data_peek")
    assert len(r2["executed"]) == 1 and r2["executed"][0]["step"] == "data_peek"
    assert set(json.loads(env_path.read_text(encoding="utf-8"))["results"]) == {"a", "b"}
    assert r2["state"] == "await_dispatch" and r2["step"] == "column_role_infer"


def test_is_dispatch_release():
    """放行匹配器:无歧义短指令全匹配才放行;疑问/否定/从句(P0 回归)与 JSON 登记不匹配"""
    for q in ("继续", "执行", "开始", "  继续执行", "执行吧", "开始吧", "继续执行吧"):
        assert scheduler.is_dispatch_release(q)
    for q in ('{"data_peek": {"input": "data/x.csv"}}', "请继续", "帮我看看数据", "",
              "执行了吗？", "开始前需要准备什么？", "继续之前，先告诉我会读取哪个文件，先别执行。"):
        assert not scheduler.is_dispatch_release(q)


def test_entry_uses_same_state_machine(sandbox):
    """入口一致性:main.py(chat 与 --resume 共用)引用的 advance/WORKFLOW 与 scheduler 同一对象"""
    import main
    assert main.advance is scheduler.advance
    assert main.WORKFLOW is scheduler.WORKFLOW