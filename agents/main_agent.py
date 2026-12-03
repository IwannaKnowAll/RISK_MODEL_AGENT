# -*- coding: utf-8 -*-
# agents/main_agent.py — 主 Agent(建模调度器,职责见 AGENT/main_agent.md)
# 只调度、不计算;装配为真实实现,重试/决策点逻辑 stub
from pathlib import Path

from qwen_agent.agents import Assistant

import agents  # noqa: F401 触发五个工具 Agent 注册
import agents.llm_oai  # noqa: F401 注册 oai_toolfix(工具结果消息字段修正)

ROOT = Path(__file__).resolve().parents[1]

#============== 状态机步骤表(项目文档【2】2 WORKFLOW 代码镜像,18 步,同源改则同改) ===============

WORKFLOW = [
    {"step": "data_peek",            "agent": "preprocess_agent", "decision": False},
    {"step": "column_role_infer",    "agent": "preprocess_agent", "decision": True},
    {"step": "pre_join_clean",       "agent": "preprocess_agent", "decision": False},
    {"step": "data_join",            "agent": "preprocess_agent", "decision": False},
    {"step": "missing_single_stats", "agent": "stats_agent",      "decision": False},
    {"step": "iv_decay_stats",       "agent": "stats_agent",      "decision": False},
    {"step": "psi_stats",            "agent": "stats_agent",      "decision": False},
    {"step": "stat_wide_merge",      "agent": "stats_agent",      "decision": False},
    {"step": "rule_screen",          "agent": "screen_agent",     "decision": False},
    {"step": "correlation_cluster",  "agent": "stats_agent",      "decision": False},
    {"step": "pre_model_importance", "agent": "stats_agent",      "decision": False},
    {"step": "stat_wide_complete",   "agent": "stats_agent",      "decision": False},
    {"step": "var_select",           "agent": "screen_agent",     "decision": True},
    {"step": "bayes_search",         "agent": "modeling_agent",   "decision": False},
    {"step": "hyperparam_choose",    "agent": "modeling_agent",   "decision": True},
    {"step": "model_train_eval",     "agent": "modeling_agent",   "decision": False},
    {"step": "model_save",           "agent": "modeling_agent",   "decision": False},
    {"step": "final_report",         "agent": "analysis_agent",   "decision": False},
]

FUNCTION_LIST = ["preprocess_agent", "stats_agent", "screen_agent", "modeling_agent", "analysis_agent"]

#============== 主 Agent 装配 ===============

def build_system_message():
    """system prompt = AGENTS.md + 主 Agent 角色文件 + 状态机步骤表"""
    parts = [
        (ROOT / "AGENTS.md").read_text(encoding="utf-8"),
        (ROOT / "AGENT" / "main_agent.md").read_text(encoding="utf-8"),
        "【状态机步骤表】按序推进,decision=True 为决策点必须等用户确认:",
    ]
    for s in WORKFLOW:
        parts.append(f"- {s['step']} → {s['agent']}(step={s['step']})"
                     + ("【决策点】" if s["decision"] else ""))
    return "\n\n".join(parts)


def build_main_agent(llm_cfg):
    """装配主 Agent:Assistant + 工具 Agent function"""
    return Assistant(
        llm=llm_cfg,
        function_list=FUNCTION_LIST,
        system_message=build_system_message(),
        name="建模调度器",
        description="风控建模全流程调度:编排、重试、决策点交互,最终报告(final_report)派分析 Agent,不做数值计算",
    )

#============== 调度逻辑 stub ===============

def retry_tool(step, run_id, max_retries):
    """失败重试(AGENT/main_agent.md【职责边界】):异常退出(非 0 且非 2/3/4)重试至多 max_retries 次;
    业务失败/依赖缺失/数据校验失败不重试,停止等用户。待实现"""
    raise NotImplementedError("失败重试逻辑待实现")


def ask_user_decision(step, run_id):
    """决策点交互(AGENTS.md 2.4 注册表标注「用户确认」的步骤):
    列角色推断(column_role_infer)、指标终筛(var_select)、超参挑选(hyperparam_choose);
    呈现内容并等用户确认,确认结果落库。待实现"""
    raise NotImplementedError("决策点交互逻辑待实现")