# -*- coding: utf-8 -*-
# agents/main_agent.py — 主 Agent(建模调度器,职责见 AGENT/main_agent.md)
# WORKFLOW 推进由纯代码状态机 agents/scheduler.py 负责;本 Agent 只做对话、流程性解读、决策点呈现
from pathlib import Path

from qwen_agent.agents import Assistant

import agents  # noqa: F401 触发五个工具 Agent 注册(供 scheduler 直调)
import agents.llm_oai  # noqa: F401 注册 oai_toolfix(工具结果消息字段修正)
from agents.llm_client import record_token_usage, resolve_model

ROOT = Path(__file__).resolve().parents[1]

FUNCTION_LIST = ["preprocess_agent", "stats_agent", "screen_agent", "modeling_agent", "analysis_agent"]

#============== 主 Agent 装配 ===============

def build_system_message():
    """system prompt = AGENTS.md + 主 Agent 角色文件 + 推进职责注记"""
    return "\n\n".join([
        (ROOT / "AGENTS.md").read_text(encoding="utf-8"),
        (ROOT / "AGENT" / "main_agent.md").read_text(encoding="utf-8"),
        "【推进职责】WORKFLOW 推进由纯代码状态机(agents/scheduler.py)执行,状态机结构化状态随用户消息附上。"
        "你只负责对话、流程性解读(成败状态、下一步)与决策点呈现;"
        "不调用工具、不推进步骤、不产出数值结论。"
        "工作流中任一位置出现报错(信封 status 非 success 或退出码非 0)时,你必须介入分析报错原因,"
        "不止转达 hint;口径见 AGENT/main_agent.md「报错介入(全局约束)」。",
    ])


def build_main_agent(llm_cfg, run_id=None):
    """装配主 Agent:纯对话 Assistant(function_list 置空,工具 Agent 注册机制保留供 scheduler 直调)。
    run_id 非空则挂 usage 回调逐次落盘:输入含工具结果或输出含工具调用→tools_call,否则 other;
    CLI 无 run 归属上下文不传不记录。
    模型取全局 override(main_agent 单位):装配时读一次,切换后由 server 失效 bot 缓存懒重建"""
    cfg = dict(llm_cfg)
    cfg["model"] = resolve_model("main_agent")
    bot = Assistant(
        llm=cfg,
        function_list=[],
        system_message=build_system_message(),
        name="建模调度器",
        description="风控建模全流程对话:流程性解读与决策点呈现,推进由代码状态机负责,不做数值计算",
    )
    if run_id:
        bot.llm.on_usage = lambda usage, hti, hto: record_token_usage(
            run_id, "tools_call" if (hti or hto) else "other", None,
            cfg["model"], usage["prompt_tokens"], usage["completion_tokens"])
    return bot