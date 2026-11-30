# -*- coding: utf-8 -*-
# agents/stats_agent.py — 统计 Agent(阶段二a/二b 指标统计,职责见 AGENT/stats_agent.md)
# 只计算统计量并落库,不做筛选判定;CLI 接线真实,工具计算在 tools/ stub
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool, run_list_files

#============== 步骤与脚本映射 ===============

SCRIPTS = {
    "missing_single_stats": "tools/missing_single.py",   # 缺失单一值统计
    "iv_decay_stats": "tools/iv_calc.py",                # IV衰减率统计
    "psi_stats": "tools/psi_calc.py",                    # PSI统计
    "correlation_cluster": "tools/correlation.py",       # 相关性聚簇
    "pre_model_importance": "tools/lgbm_importance.py",  # 预模型重要度
}

#============== function 注册 ===============

@register_tool("stats_agent")
class StatsAgent(BaseTool):
    description = "统计 Agent:阶段二a/二b 指标统计,只计算不判定。step=missing_single_stats/iv_decay_stats/psi_stats/correlation_cluster/pre_model_importance;step=list_files 文件清单(通用工具,必传 input=目录实际路径,不落库)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": list(SCRIPTS) + ["list_files"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 run 级 config/runs/{run_id}.json"},
            "input": {"type": "string", "description": "list_files:待列出文件的目录实际路径,由用户在对话中提供"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        if p["step"] == "list_files":
            return run_list_files(p)
        return run_tool(SCRIPTS[p["step"]], p["run_id"], p.get("config"))