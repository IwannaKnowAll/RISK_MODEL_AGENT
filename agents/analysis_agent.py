# -*- coding: utf-8 -*-
# agents/analysis_agent.py — 分析 Agent(任意阶段,职责见 AGENT/analysis_agent.md)
# 只读 artifacts/ 与宽表,输出分析建议,不做数值计算;结论落库 {run_id}_analysis_<步骤英文名>.json
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_list_files

#============== function 注册 ===============

@register_tool("analysis_agent")
class AnalysisAgent(BaseTool):
    description = "分析 Agent:只读 artifacts/ 与宽表,输出分析建议与最终报告,不做数值计算,结论落库 analysis 产物;WORKFLOW 步骤的执行调度归对应工具 Agent,误派本 Agent 一律 wrong_agent 拒绝;step=list_files 文件清单(通用工具,必传 input=目录实际路径,不落库)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "description": "待分析的步骤英文名,如 iv_decay_stats、model_train_eval;或 list_files 文件清单"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "input": {"type": "string", "description": "list_files:待列出文件的目录实际路径,由用户在对话中提供"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        if p.get("step") == "list_files":
            return run_list_files(p)
        # 路由硬门禁:WORKFLOW 步骤执行归步骤表指定 Agent,误派分析 Agent 直接拒绝
        from agents.main_agent import WORKFLOW  # 懒 import 防循环依赖
        route = {s["step"]: s["agent"] for s in WORKFLOW}
        if p.get("step") in route:
            return json.dumps({"status": "error", "error": {
                "code": "wrong_agent",
                "message": f"{p['step']} 为 WORKFLOW 步骤,执行 Agent 为 {route[p['step']]},非分析 Agent",
                "hint": f"改调 {route[p['step']]}(step={p['step']});分析 Agent 仅承接分析建议与最终报告"}},
                ensure_ascii=False)
        return self.analyze(p)

#============== 业务逻辑 stub ===============

    def analyze(self, p):
        """读取指定步骤 artifact 与宽表,输出分析建议并落库
        {run_id}_analysis_<步骤英文名>.json,供报告汇总引用。待实现"""
        raise NotImplementedError("分析建议待实现")