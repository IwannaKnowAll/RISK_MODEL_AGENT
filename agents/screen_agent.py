# -*- coding: utf-8 -*-
# agents/screen_agent.py — 筛选 Agent(规则初筛与指标终筛,职责见 AGENT/screen_agent.md)
# 判定一律解析 config screen_rules,禁止写死阈值
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool
from tools.common import paths

#============== function 注册 ===============

@register_tool("screen_agent")
class ScreenAgent(BaseTool):
    description = "筛选 Agent:规则初筛与指标终筛。step=fst_var_select 规则初筛(无新增 artifact,kept/reason 写回宽表);step=final_var_select 指标终筛(需用户确认)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["fst_var_select", "final_var_select"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 runs/{run_id}/config.json(run 级 config)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config") or str(paths.run_config_path(run_id))
        if step == "fst_var_select":
            return run_tool("tools/fst_var_select.py", run_id, step, cfg)
        if step == "final_var_select":
            return run_tool("tools/final_var_select.py", run_id, step, cfg)
        raise ValueError(f"未知步骤:{step}")