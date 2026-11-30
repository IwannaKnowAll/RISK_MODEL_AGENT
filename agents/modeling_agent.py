# -*- coding: utf-8 -*-
# agents/modeling_agent.py — 建模 Agent(阶段四 建模,职责见 AGENT/modeling_agent.md)
# CLI 接线真实,寻参/训练计算在 tools/ stub
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool, run_list_files

#============== function 注册 ===============

@register_tool("modeling_agent")
class ModelingAgent(BaseTool):
    description = "建模 Agent:阶段四建模。step=bayes_search 贝叶斯寻参;step=hyperparam_choose 呈现候选供用户挑选(需用户确认);step=model_train_eval 正式建模与评估;step=list_files 文件清单(通用工具,必传 input=目录实际路径,不落库)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["bayes_search", "hyperparam_choose", "model_train_eval", "list_files"], "description": "执行步骤"},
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
        if step == "bayes_search":
            return run_tool("tools/bayes_search.py", run_id, cfg)
        if step == "hyperparam_choose":
            return self.hyperparam_choose(p)
        if step == "model_train_eval":
            return run_tool("tools/model_train.py", run_id, cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 业务逻辑 stub ===============

    def hyperparam_choose(self, p):
        """4.2 超参挑选(文档 §4.4.2):呈现 top_n_trials 候选的
        「参数组 × oot AUC × oot KS × train-oot gap」对比表,用户指定后落库 hyperparam_choose artifact。待实现"""
        raise NotImplementedError("超参挑选呈现待实现")