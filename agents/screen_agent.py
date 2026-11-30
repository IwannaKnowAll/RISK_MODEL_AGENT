# -*- coding: utf-8 -*-
# agents/screen_agent.py — 筛选 Agent(阶段三a/三b 指标筛选,职责见 AGENT/screen_agent.md)
# 判定一律解析 config screen_rules,禁止写死阈值
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool, run_list_files

#============== function 注册 ===============

@register_tool("screen_agent")
class ScreenAgent(BaseTool):
    description = "筛选 Agent:阶段三a/三b 指标筛选。step=rule_screen 规则初筛(无新增 artifact,kept/reason 写回宽表);step=var_select 指标终筛(需用户确认);step=list_files 文件清单(通用工具,必传 input=目录实际路径,不落库)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["rule_screen", "var_select", "list_files"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 run 级 config/runs/{run_id}.json"},
            "input": {"type": "string", "description": "list_files:待列出文件的目录实际路径,由用户在对话中提供"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config")
        if step == "list_files":
            return run_list_files(p)
        if step == "rule_screen":
            return self.rule_screen(p)
        if step == "var_select":
            return run_tool("tools/var_select.py", run_id, cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 业务逻辑 stub ===============

    def rule_screen(self, p):
        """3a.1 规则初筛(文档 §4.3a.1):按 config screen_rules 对统计量宽表
        执行剔除/预警判定,kept/reason 写回宽表 parquet,瀑布表写入 stat_wide_merge 信封,不新增 artifact。待实现"""
        raise NotImplementedError("初筛判定待实现")