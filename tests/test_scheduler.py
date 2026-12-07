# -*- coding: utf-8 -*-
# tests/test_scheduler.py — scheduler 调度层单测:定位/决策暂停恢复/fst_var_select 特判/推进停止/入口一致性
from agents import scheduler
from agents.scheduler import WORKFLOW, advance, locate_next
from conftest import RUN


def test_locate_empty_run(envelope):
    """空 run:首个待执行为数据窥探(data_peek)"""
    loc = locate_next(RUN)
    assert loc == {"state": "pending", "step": "data_peek", "agent": "preprocess_agent", "decision": False}


def test_locate_progress(envelope):
    """预置前两步信封(决策步已确认):定位到拼表前清洗(pre_join_clean)"""
    envelope("data_peek")
    envelope("column_role_infer", {"user_confirmed": True})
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
    assert loc["state"] == "pending" and loc["step"] == "pre_join_clean"


def test_fst_var_select_special_case(envelope):
    """规则初筛(fst_var_select)无自身信封:stat_wide_merge 信封含 waterfall 视为已完成;
    前置门:分析信封缺失 → 路由分析 Agent;user_confirmed=false → paused;true → 路由筛选 Agent"""
    for step in ("data_peek", "column_role_infer", "pre_join_clean", "data_join",
                 "missing_single_stats", "iv_decay_stats", "psi_stats"):
        envelope(step, {"user_confirmed": True})
    envelope("stat_wide_merge", {})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "fst_var_select" and loc["agent"] == "analysis_agent"
    envelope("analysis_fst_var_select", {"user_confirmed": False})
    loc = locate_next(RUN)
    assert loc["state"] == "paused" and loc["step"] == "fst_var_select"
    envelope("analysis_fst_var_select", {"user_confirmed": True})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "fst_var_select" and loc["agent"] == "screen_agent"
    envelope("stat_wide_merge", {"waterfall": []})
    loc = locate_next(RUN)
    assert loc["state"] == "pending" and loc["step"] == "correlation_cluster"


def test_locate_all_done(envelope):
    """18 步全完成(fst_var_select 由 waterfall 特判)→ done"""
    for s in WORKFLOW:
        if s["step"] == "fst_var_select":
            continue
        results = {"user_confirmed": True} if s["decision"] else {}
        if s["step"] == "stat_wide_merge":
            results["waterfall"] = []
        envelope(s["step"], results)
    assert locate_next(RUN) == {"state": "done"}


def test_advance_stops_on_failure(envelope, cfg):
    """推进遇失败步骤(column_role_infer 缺 data_y):stopped/error/exit 2,不裸崩,error.hint 供 LLM 解读"""
    cfg()  # run 级 config 起 run 必建;column_role_infer 需读 mock_mode 开关
    envelope("data_peek")
    r = advance(RUN)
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
    """done 空转:18 步全完成后 advance 两次均返回 done 且 executed==[],artifacts 全部文件字节不变"""
    for s in WORKFLOW:
        if s["step"] == "fst_var_select":
            continue
        results = {"user_confirmed": True} if s["decision"] else {}
        if s["step"] == "stat_wide_merge":
            results["waterfall"] = []
        envelope(s["step"], results)
    before = {p.name: p.read_bytes() for p in (sandbox / "artifacts").iterdir()}
    r1 = advance(RUN)
    r2 = advance(RUN)
    assert r1 == r2 == {"state": "done", "executed": []}
    assert {p.name: p.read_bytes() for p in (sandbox / "artifacts").iterdir()} == before


def test_entry_uses_same_state_machine(sandbox):
    """入口一致性:main.py(chat 与 --resume 共用)引用的 advance/WORKFLOW 与 scheduler 同一对象"""
    import main
    assert main.advance is scheduler.advance
    assert main.WORKFLOW is scheduler.WORKFLOW