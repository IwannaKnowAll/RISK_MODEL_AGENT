# -*- coding: utf-8 -*-
# agents/stats_agent.py — 统计 Agent(指标统计与统计量宽表,职责见 AGENT/stats_agent.md)
# 只计算统计量并落库,不做筛选判定;CLI 接线真实,工具计算在 tools/ stub
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool

#============== 步骤与脚本映射 ===============

SCRIPTS = {
    "missing_single_stats": "tools/missing_single.py",   # 缺失单一值统计
    "iv_decay_stats": "tools/iv_calc.py",                # IV衰减率统计
    "psi_stats": "tools/psi_calc.py",                    # PSI统计
    "stat_wide_merge": "tools/stat_merge.py",            # 统计量宽表合并(第一次调用)
    "correlation_cluster": "tools/correlation.py",       # 相关性聚簇
    "pre_model_importance": "tools/lgbm_importance.py",  # 预模型重要度
    "stat_wide_complete": "tools/stat_merge.py",         # 统计量宽表补齐(第二次调用)
}

# 同一脚本两次调用的区分参数(工具侧 --phase 解析在 stat_merge.py 实现阶段落地)
EXTRA_ARGS = {
    "stat_wide_merge": ["--phase", "merge"],
    "stat_wide_complete": ["--phase", "complete"],
}

#============== function 注册 ===============

@register_tool("stats_agent")
class StatsAgent(BaseTool):
    description = "统计 Agent:指标统计与统计量宽表,只计算不判定。step=missing_single_stats/iv_decay_stats/psi_stats/stat_wide_merge/correlation_cluster/pre_model_importance/stat_wide_complete"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": list(SCRIPTS), "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 config/runs/{run_id}.json(run 级 config)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step = p["step"]
        return run_tool(SCRIPTS[step], p["run_id"], step, p.get("config"), EXTRA_ARGS.get(step))