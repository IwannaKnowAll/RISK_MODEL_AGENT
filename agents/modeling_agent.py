# -*- coding: utf-8 -*-
# agents/modeling_agent.py — 建模 Agent(寻参与建模评估,职责见 AGENT/modeling_agent.md)
# CLI 接线真实,寻参/训练计算在 tools/ stub
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents import llm_client
from agents.tool_runner import run_tool
from tools.common import paths
from tools.common.artifact import BusinessError, read_latest, write_artifact
from tools.common.eval_tables import rank_trials

#============== function 注册 ===============

@register_tool("modeling_agent")
class ModelingAgent(BaseTool):
    description = "建模 Agent:寻参与建模评估。step=bayes_search 贝叶斯寻参;step=shap_contrib_analysis SHAP贡献分析(test/oot 贡献漂移+LLM调整建议);step=hyperparam_choose 呈现候选供用户挑选(需用户确认);step=model_train_eval 正式建模与评估;step=model_save 模型保存"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["bayes_search", "shap_contrib_analysis", "hyperparam_choose", "model_train_eval", "model_save"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 runs/{run_id}/config.json(run 级 config)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config") or str(paths.run_config_path(run_id))
        if step == "bayes_search":
            return run_tool("tools/bayes_search.py", run_id, "bayes_search", cfg)
        if step == "shap_contrib_analysis":
            return self.shap_contrib_analysis(p)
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
                   "hint": "step 须为 bayes_search/shap_contrib_analysis/hyperparam_choose/model_train_eval/model_save 之一"})
        return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)

#============== 业务逻辑 ===============

    def shap_contrib_analysis(self, p):
        """SHAP贡献分析(shap_contrib_analysis):tools/shap_contrib.py 算漂移落库后,
        本 Agent 读 drift_table/cross_trial 调 LLM 产文本调整建议写回 llm_advice
        (AGENTS.md 3.1 例外二:数值只出自 tools/,LLM 仅产文本建议,固定标注不构成决策)"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or str(paths.run_config_path(run_id))
        line = run_tool("tools/shap_contrib.py", run_id, "shap_contrib_analysis", cfg_path)
        r = json.loads(line)
        if r["status"] != "success":
            return line
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            return line  # MOCK 通路:mock 已产确定性 llm_advice,不调 LLM
        env = read_latest(run_id, "shap_contrib_analysis")
        res = env["results"]
        if res.get("cross_trial") is None:
            return line  # oot 退化:llm_advice 保持 null
        brief = [{k: t[k] for k in ("trial_id", "shap_max_drift_ratio",
                                    "shap_max_drift_feature", "shap_mean_share_delta")}
                 for t in res["trials"]]
        prompt = (
            "你是风控建模 SHAP 贡献漂移分析助手。以下数值均由 tools/ 计算产出,"
            "禁止你自行计算或编造任何新数值;仅基于给定数值产出中文文本超参/特征调整建议,简洁分条。\n"
            f"跨 trial 特征漂移汇总(mean_share_delta 降序):{json.dumps(res['cross_trial'], ensure_ascii=False)}\n"
            f"逐 trial 漂移摘要:{json.dumps(brief, ensure_ascii=False)}")
        text = llm_client.call_llm([{"role": "user", "content": prompt}],
                                   run_id=run_id, category="node_infer", node="shap_contrib_analysis")
        res["llm_advice"] = {"text": text, "note": "仅参考建议，不构成决策"}
        write_artifact(run_id, "shap_contrib_analysis", env["tool"], params=env["params"],
                       status="success", results=res, summary=env["summary"])
        return line

    def hyperparam_choose(self, p):
        """超参挑选(hyperparam_choose,纯确定性不走 LLM,口径见 AGENT/modeling_agent.md「超参评价规则」):
        读贝叶斯寻参(bayes_search)信封 trials,rank_trials 加 status 列并按 params_sort_rules 加权排序
        取 TOP top_n_trials 候选;默认 chosen=排序第 1 名参数列,user_confirmed=false 待用户确认"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or str(paths.run_config_path(run_id))
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            # MOCK 通路:取寻参首位 trial 为 chosen,协议与真实实现一致
            from tools.mocks.agent_mocks import hyperparam_choose_mock
            return hyperparam_choose_mock(p)
        try:
            env = read_latest(run_id, "bayes_search")  # 上游寻参信封(trials 扁平 dict 行)
            sort_rules = cfg["params_sort_rules"]
            candidates = rank_trials(env["results"]["trials"], sort_rules, cfg["top_n_trials"])
            shap_env = read_latest(run_id, "shap_contrib_analysis")  # SHAP 漂移摘要 3 列纯抽取
            shap_map = {t["trial_id"]: t for t in shap_env["results"]["trials"]}
            for c in candidates:
                t = shap_map.get(c["trial_id"])  # TOP shap_top_n 之外 trial 或 shap 退化 → 3 列 null
                for col in ("shap_max_drift_ratio", "shap_max_drift_feature", "shap_mean_share_delta"):
                    c[col] = t[col] if t else None
        except BusinessError as e:
            # 协议 4.5:业务失败先落失败信封到 errors/ 再返回统一状态行
            out = write_artifact(
                run_id, "hyperparam_choose", "agents/modeling_agent.py", params=p, status="error",
                error={"code": e.code, "message": e.message, "hint": e.hint})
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