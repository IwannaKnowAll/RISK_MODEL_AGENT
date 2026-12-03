# -*- coding: utf-8 -*-
# agents/modeling_agent.py — 建模 Agent(寻参与建模评估,职责见 AGENT/modeling_agent.md)
# CLI 接线真实,寻参/训练计算在 tools/ stub
import json

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool

#============== function 注册 ===============

@register_tool("modeling_agent")
class ModelingAgent(BaseTool):
    description = "建模 Agent:寻参与建模评估。step=bayes_search 贝叶斯寻参;step=hyperparam_choose 呈现候选供用户挑选(需用户确认);step=model_train_eval 正式建模与评估;step=model_save 模型保存"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["bayes_search", "hyperparam_choose", "model_train_eval", "model_save"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 config/runs/{run_id}.json(run 级 config)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config") or f"config/runs/{run_id}.json"
        if step == "bayes_search":
            return run_tool("tools/bayes_search.py", run_id, "bayes_search", cfg)
        if step == "hyperparam_choose":
            return self.hyperparam_choose(p)
        if step == "model_train_eval":
            return run_tool("tools/model_train.py", run_id, "model_train_eval", cfg)
        if step == "model_save":
            return run_tool("tools/model_save.py", run_id, "model_save", cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 业务逻辑 stub ===============

    def hyperparam_choose(self, p):
        """超参挑选(hyperparam_choose,口径见 AGENT/modeling_agent.md「步骤详细口径」):
        呈现 top_n_trials 候选的「参数组 × test AUC × test KS × train-test gap」对比表并给出推荐,用户指定后落库 hyperparam_choose artifact。待实现"""
        raise NotImplementedError("超参挑选呈现待实现")