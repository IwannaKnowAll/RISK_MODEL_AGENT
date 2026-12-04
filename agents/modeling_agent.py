# -*- coding: utf-8 -*-
# agents/modeling_agent.py — 建模 Agent(寻参与建模评估,职责见 AGENT/modeling_agent.md)
# CLI 接线真实,寻参/训练计算在 tools/ stub
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool
from tools.common.artifact import BusinessError, read_latest, write_artifact
from tools.common.eval_tables import rank_trials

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
        # 协议 4.5:未知步骤属非法入参,先落失败信封到 errors/ 再返回统一状态行
        out = write_artifact(
            run_id, step, "agents/modeling_agent.py", params=p, status="error",
            error={"code": "invalid_param",
                   "message": f"未知步骤:{step}",
                   "hint": "step 须为 bayes_search/hyperparam_choose/model_train_eval/model_save 之一"},
            out_dir="errors")
        return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)

#============== 业务逻辑 ===============

    def hyperparam_choose(self, p):
        """超参挑选(hyperparam_choose,纯确定性不走 LLM,口径见 AGENT/modeling_agent.md「超参评价规则」):
        读贝叶斯寻参(bayes_search)信封 trials,rank_trials 加 status 列并按 params_sort_rules 加权排序
        取 TOP top_n_trials 候选;默认 chosen=排序第 1 名参数列,user_confirmed=false 待用户确认"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or f"config/runs/{run_id}.json"
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            # MOCK 通路:取寻参首位 trial 为 chosen,协议与真实实现一致
            from tools.mocks.agent_mocks import hyperparam_choose_mock
            return hyperparam_choose_mock(p)
        try:
            env = read_latest(run_id, "bayes_search")  # 上游寻参信封(trials 扁平 dict 行)
            sort_rules = cfg["params_sort_rules"]
            candidates = rank_trials(env["results"]["trials"], sort_rules, cfg["top_n_trials"])
        except BusinessError as e:
            # 协议 4.5:业务失败先落失败信封到 errors/ 再返回统一状态行
            out = write_artifact(
                run_id, "hyperparam_choose", "agents/modeling_agent.py", params=p, status="error",
                error={"code": e.code, "message": e.message, "hint": e.hint}, out_dir="errors")
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        first = candidates[0]  # 默认 chosen=排序第 1 名
        chosen_params = {k: first[k] for k in cfg["search"]["search_space"]}  # 参数列=search_space 键
        results = {"candidates": candidates, "sort_rules": sort_rules,
                   "chosen_params": chosen_params, "chosen_by": "user",
                   "trial_id": first["trial_id"], "user_confirmed": False}
        summary = {"trial_id": first["trial_id"], "n_candidates": len(candidates),
                   "n_fail": sum(1 for r in candidates if r["status"] == "Fail")}
        out = write_artifact(run_id, "hyperparam_choose", "agents/modeling_agent.py",
                             params=p, status="success", results=results, summary=summary)
        return json.dumps({"out": out, "status": "success", "summary": summary, "exit_code": 0}, ensure_ascii=False)