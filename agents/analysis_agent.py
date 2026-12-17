# -*- coding: utf-8 -*-
# agents/analysis_agent.py — 分析 Agent(任意阶段,职责见 AGENT/analysis_agent.md)
# 只读 artifacts/ 与宽表,输出分析建议,不做数值计算;结论落库 {run_id}_analysis_<步骤英文名>.json
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents import llm_client
from agents.tool_runner import run_tool
from tools.common.artifact import analysis_lock, write_artifact
from tools.common.rules import validate_suggested_clean, validate_suggested_rules

#============== 前置分析异步辅助:上游失效复核与锁内写回 ===============

def _upstream_ts(run_id, upstream):
    """读上游信封 timestamp(缺失记 None),作失效复核基线"""
    p = Path("artifacts") / run_id / f"{run_id}_{upstream}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8")).get("timestamp")


def _invalidate_analysis(run_id, step, p, line):
    """失效路径:分析信封未确认 → 删除并落失败信封;已确认 → 弃写回,返原 --analyze 成功 line"""
    env_path = Path("artifacts") / run_id / f"{run_id}_analysis_{step}.json"
    if env_path.exists():
        env = json.loads(env_path.read_text(encoding="utf-8"))
        if (env.get("results") or {}).get("user_confirmed") is True:
            return line
        env_path.unlink()
    out = write_artifact(run_id, step, "agents/analysis_agent.py", params=p, status="error",
                         error={"code": "business_error",
                                "message": "前置分析已失效:上游变更或回退,请重新分析",
                                "hint": "在确认卡点「重新分析」重新执行前置分析"},
                         out_dir="errors", name=f"{run_id}_analysis_{step}.json")
    return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)


def _write_advice_locked(run_id, step, env_path, advice, upstream, baseline_ts, p, line):
    """llm_advice 写回:锁内复核上游 + 读-改-写(重读信封防覆盖并发确认);失效/缺失走失效路径"""
    with analysis_lock(run_id):
        if _upstream_ts(run_id, upstream) != baseline_ts or not env_path.exists():
            return _invalidate_analysis(run_id, step, p, line)
        env = json.loads(env_path.read_text(encoding="utf-8"))
        res = env["results"]
        res["llm_advice"] = advice
        write_artifact(run_id, step, env["tool"], params=env["params"], status="success",
                       results=res, summary=env["summary"], name=f"{run_id}_analysis_{step}.json")
    return line


#============== function 注册 ===============

@register_tool("analysis_agent")
class AnalysisAgent(BaseTool):
    description = "分析 Agent:任意阶段只读 artifacts/ 与宽表,对中间过程与最终结果输出分析建议,不做数值计算,结论落库 analysis 产物;清洗前置分析(step=pre_join_clean):调 tools/data_clean.py --analyze 产指标统计与预填替换值分析文件并调 LLM 产替换建议供用户逐列确认参考;初筛前置分析(step=fst_var_select):调 tools/fst_var_select.py --analyze 产分位总览/阈值敏感性/方案对比三表分析文件并调 LLM 产阈值调整建议供用户定阈值参考;终筛前置分析(step=final_var_select):调 tools/final_var_select.py --analyze 产存活指标统计量分析文件并调 LLM 产删除建议,协助用户终筛决策;另执行 WORKFLOW 步骤最终报告(final_report),读正式建模评估(model_train_eval)信封分 sheet 整合评估表与图,产出 reports/{run_id}_final_report.xlsx 与报告 artifact"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "description": "待分析的步骤英文名,如 iv_decay_stats、model_train_eval;pre_join_clean 执行清洗前置分析;fst_var_select 执行初筛前置分析;final_var_select 执行终筛前置分析;final_report 执行最终报告"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        # 协议 4.5:缺 step/run_id 先落失败信封到 errors/ 再返回统一状态行
        missing = [k for k in ("step", "run_id") if not p.get(k)]
        if missing:
            out = write_artifact(
                p.get("run_id") or "unknown", p.get("step") or "unknown", "agents/analysis_agent.py",
                params=p, status="error",
                error={"code": "missing_param",
                       "message": f"缺少必传参数:{'、'.join(missing)}",
                       "hint": "请补齐 step(待分析步骤英文名)与 run_id 后重试"},
                out_dir="errors")
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        return self.analyze(p)

#============== 业务逻辑 stub ===============

    def analyze(self, p):
        """读取指定步骤 artifact 与宽表,输出分析建议并落库
        {run_id}_analysis_<步骤英文名>.json,供最终报告引用;
        step=pre_join_clean 走清洗前置分析分支;step=fst_var_select 走初筛前置分析分支;
        step=final_var_select 走终筛前置分析分支;step=final_report 走最终报告分支。其余待实现"""
        if p["step"] == "final_report":
            return self.final_report(p)
        if p["step"] == "pre_join_clean":
            return self.clean_pre_analysis(p)
        if p["step"] == "fst_var_select":
            return self.fst_pre_analysis(p)
        if p["step"] == "final_var_select":
            return self.final_pre_analysis(p)
        return self._stub_return(p, "分析建议待实现", "补齐分析建议实现后再继续")

    def clean_pre_analysis(self, p):
        """清洗前置分析(口径见 AGENT/analysis_agent.md「清洗前置分析」):
        调 tools/data_clean.py --analyze 产 {run_id}_analysis_pre_join_clean.json
        (指标统计 feature_stats 与预填 clean_values),再调 LLM 逐指标推理异常值/特殊值
        产替换建议写回 llm_advice(AGENTS.md 3.1 例外三:数值只出自 tools/,LLM 仅产文本建议
        与 suggested_clean,tools/common/rules.py 校验,固定标注不构成决策);
        用户逐列确认写回 user_confirmed=true 后,预处理 Agent 才执行清洗"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or f"config/runs/{run_id}.json"
        line = run_tool("tools/data_clean.py", run_id, "pre_join_clean", cfg_path,
                        extra_args=["--analyze"])
        r = json.loads(line)
        if r["status"] != "success":
            return line
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            return line  # MOCK 通路:mock 已产确定性 llm_advice,不调 LLM
        # 上游失效复核基线:column_role_infer 信封 timestamp(缺失记 None)
        upstream = "column_role_infer"
        baseline_ts = _upstream_ts(run_id, upstream)
        env_path = Path("artifacts") / run_id / f"{run_id}_analysis_pre_join_clean.json"
        env = json.loads(env_path.read_text(encoding="utf-8"))
        res = env["results"]
        clean_values = res.get("clean_values") or []
        if not clean_values:
            return line  # 无 feature 指标:llm_advice 保持 null,交决策点裁决
        if _upstream_ts(run_id, upstream) != baseline_ts:
            return _invalidate_analysis(run_id, "pre_join_clean", p, line)
        presets = cfg.get("data", {}).get("clean_presets") or []
        prompt = (
            "你是风控建模清洗前置分析助手。以下统计量均由 tools/ 计算产出,"
            "禁止你自行计算或编造任何新数值;仅基于给定指标统计逐指标推理异常值/特殊值,"
            "产出中文文本替换建议,简洁分条。\n"
            f"指标统计(高频值top_values/分位点/预设命中preset_hits):{json.dumps(res['feature_stats'], ensure_ascii=False)}\n"
            f"清洗预设:{json.dumps(presets, ensure_ascii=False)}\n"
            f"预填替换值:{json.dumps(clean_values, ensure_ascii=False)}\n"
            '只输出 JSON 对象,含 text(中文建议文本)与 suggested_clean(建议替换值数组,每元素含 '
            "file_key/col/values/fill 四键:col 须属预填指标,values 元素须取自该列高频值候选或预设值,"
            "fill 为 null(转 nan)或自定义数值)两键。不要输出任何其他文本。")
        max_retries = int(cfg.get("max_retries", 2))
        advice = None
        for _ in range(max_retries + 1):
            text = llm_client.call_llm([{"role": "user", "content": prompt}],
                                       run_id=run_id, category="node_infer", node="clean_pre_analysis")
            try:
                # 容忍代码围栏等包裹:截取首个 { 到末个 } 的 JSON 对象
                obj = json.loads(text[text.find("{"):text.rfind("}") + 1])
                if not isinstance(obj, dict) or not isinstance(obj.get("text"), str):
                    raise ValueError("LLM 输出不符合 {text, suggested_clean} 约定")
                err = validate_suggested_clean(obj.get("suggested_clean"), clean_values,
                                               res["feature_stats"], presets)
                if err:
                    raise ValueError(err)
                advice = obj
                break
            except (ValueError, TypeError):
                continue
        if advice is None:
            # 协议 4.5:LLM 建议重试耗尽先落失败信封到 errors/ 再返回统一状态行
            out = write_artifact(
                run_id, "pre_join_clean", "agents/analysis_agent.py", params=p, status="error",
                error={"code": "business_error",
                       "message": "清洗前置分析 LLM 建议输出非法(重试耗尽)",
                       "hint": "回复「重试」重新执行清洗前置分析"},
                out_dir="errors", name=f"{run_id}_analysis_pre_join_clean.json")
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        # llm_advice 写回:锁内复核上游 + 读-改-写(重读信封防覆盖并发确认),失效走失效路径
        advice_payload = {"text": advice["text"], "suggested_clean": advice["suggested_clean"],
                          "note": "仅参考建议，不构成决策"}
        return _write_advice_locked(run_id, "pre_join_clean", env_path, advice_payload,
                                    upstream, baseline_ts, p, line)

    def fst_pre_analysis(self, p):
        """初筛前置分析(口径见 AGENT/analysis_agent.md「步骤详细口径」):
        调 tools/fst_var_select.py --analyze 产 {run_id}_analysis_fst_var_select.json
        (分位总览/阈值敏感性/方案对比三表),再调 LLM 产阈值调整建议写回 llm_advice
        (AGENTS.md 3.1 例外:数值只出自 tools/,LLM 仅产文本建议与 suggested_rules,
        阈值须取自敏感性候选,tools/common/rules.py 校验,固定标注不构成决策);
        用户确认写回 user_confirmed=true 后,筛选 Agent 才执行初筛"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or f"config/runs/{run_id}.json"
        line = run_tool("tools/fst_var_select.py", run_id, "fst_var_select", cfg_path,
                        extra_args=["--analyze"])
        r = json.loads(line)
        if r["status"] != "success":
            return line
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            return line  # MOCK 通路:mock 已产确定性 llm_advice,不调 LLM
        # 上游失效复核基线:stat_wide_merge 信封 timestamp(缺失记 None)
        upstream = "stat_wide_merge"
        baseline_ts = _upstream_ts(run_id, upstream)
        env_path = Path("artifacts") / run_id / f"{run_id}_analysis_fst_var_select.json"
        env = json.loads(env_path.read_text(encoding="utf-8"))
        res = env["results"]
        rules = cfg.get("screen_rules") or []
        sens = res.get("sensitivity") or []
        if not sens:
            return line  # 无 exclude 级统计量:llm_advice 不产,交决策点裁决
        if _upstream_ts(run_id, upstream) != baseline_ts:
            return _invalidate_analysis(run_id, "fst_var_select", p, line)
        prompt = (
            "你是风控建模初筛阈值分析助手。以下统计量均由 tools/ 计算产出,"
            "禁止你自行计算或编造任何新数值;仅基于给定敏感性表产出中文文本阈值调整建议,简洁分条。\n"
            f"阈值敏感性表(统计量/op/候选分位阈值threshold/全规则存活数survivors):{json.dumps(sens, ensure_ascii=False)}\n"
            f"当前 config 规则:{json.dumps(rules, ensure_ascii=False)}\n"
            '只输出 JSON 对象,含 text(中文建议文本)与 suggested_rules(完整规则列表,与当前 config 规则逐项对应,'
            "stat/op/level 须与 config 一致,exclude 级规则 value 必须取自对应统计量的敏感性候选阈值,"
            "其余规则 value 与 config 一致)两键。不要输出任何其他文本。")
        max_retries = int(cfg.get("max_retries", 2))
        advice = None
        for _ in range(max_retries + 1):
            text = llm_client.call_llm([{"role": "user", "content": prompt}],
                                       run_id=run_id, category="node_infer", node="fst_pre_analysis")
            try:
                # 容忍代码围栏等包裹:截取首个 { 到末个 } 的 JSON 对象
                obj = json.loads(text[text.find("{"):text.rfind("}") + 1])
                if not isinstance(obj, dict) or not isinstance(obj.get("text"), str):
                    raise ValueError("LLM 输出不符合 {text, suggested_rules} 约定")
                err = validate_suggested_rules(obj.get("suggested_rules"), rules, sens)
                if err:
                    raise ValueError(err)
                advice = obj
                break
            except (ValueError, TypeError):
                continue
        if advice is None:
            # 协议 4.5:LLM 建议重试耗尽先落失败信封到 errors/ 再返回统一状态行
            out = write_artifact(
                run_id, "fst_var_select", "agents/analysis_agent.py", params=p, status="error",
                error={"code": "business_error",
                       "message": "初筛前置分析 LLM 建议输出非法(重试耗尽)",
                       "hint": "回复「重试」重新执行初筛前置分析"},
                out_dir="errors", name=f"{run_id}_analysis_fst_var_select.json")
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        # llm_advice 写回:锁内复核上游 + 读-改-写(重读信封防覆盖并发确认),失效走失效路径
        advice_payload = {"text": advice["text"], "suggested_rules": advice["suggested_rules"],
                          "note": "仅参考建议，不构成决策"}
        return _write_advice_locked(run_id, "fst_var_select", env_path, advice_payload,
                                    upstream, baseline_ts, p, line)

    def final_pre_analysis(self, p):
        """终筛前置分析(口径见 AGENT/analysis_agent.md「步骤详细口径」):
        调 tools/final_var_select.py --analyze 产 {run_id}_analysis_final_var_select.json
        (存活指标统计量 feature_stats),再调 LLM 产删除建议写回 llm_advice
        (AGENTS.md 3.1 例外三:数值只出自 tools/,LLM 仅产文本建议与 suggested_drop,固定标注不构成决策);
        用户确认写回 user_confirmed=true 后,筛选 Agent 才执行终筛"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or f"config/runs/{run_id}.json"
        line = run_tool("tools/final_var_select.py", run_id, "final_var_select", cfg_path,
                        extra_args=["--analyze"])
        r = json.loads(line)
        if r["status"] != "success":
            return line
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            return line  # MOCK 通路:mock 已产确定性 llm_advice,不调 LLM
        # 上游失效复核基线:stat_wide_complete 信封 timestamp(缺失记 None)
        upstream = "stat_wide_complete"
        baseline_ts = _upstream_ts(run_id, upstream)
        env_path = Path("artifacts") / run_id / f"{run_id}_analysis_final_var_select.json"
        env = json.loads(env_path.read_text(encoding="utf-8"))
        res = env["results"]
        feats = [row["feature"] for row in res["feature_stats"]]
        if not feats:
            return line  # 无存活指标:llm_advice 保持 null,交决策点裁决
        if _upstream_ts(run_id, upstream) != baseline_ts:
            return _invalidate_analysis(run_id, "final_var_select", p, line)
        prompt = (
            "你是风控建模指标终筛分析助手。以下统计量均由 tools/ 计算产出,"
            "禁止你自行计算或编造任何新数值;仅基于给定统计量产出中文文本删除建议,简洁分条。\n"
            f"初筛存活指标统计量:{json.dumps(res['feature_stats'], ensure_ascii=False)}\n"
            '只输出 JSON 对象,含 text(中文建议文本)与 suggested_drop(建议删除的指标名数组,'
            f"元素必须属于存活指标:{json.dumps(feats, ensure_ascii=False)})两键。不要输出任何其他文本。")
        max_retries = int(cfg.get("max_retries", 2))
        advice = None
        for _ in range(max_retries + 1):
            text = llm_client.call_llm([{"role": "user", "content": prompt}],
                                       run_id=run_id, category="node_infer", node="final_pre_analysis")
            try:
                # 容忍代码围栏等包裹:截取首个 { 到末个 } 的 JSON 对象
                obj = json.loads(text[text.find("{"):text.rfind("}") + 1])
                if (not isinstance(obj, dict) or not isinstance(obj.get("text"), str)
                        or not isinstance(obj.get("suggested_drop"), list)
                        or not set(obj["suggested_drop"]) <= set(feats)):
                    raise ValueError("LLM 输出不符合 {text, suggested_drop⊆存活指标} 约定")
                advice = obj
                break
            except (ValueError, TypeError):
                continue
        if advice is None:
            # 协议 4.5:LLM 建议重试耗尽先落失败信封到 errors/ 再返回统一状态行
            out = write_artifact(
                run_id, "final_var_select", "agents/analysis_agent.py", params=p, status="error",
                error={"code": "business_error",
                       "message": "终筛前置分析 LLM 建议输出非法(重试耗尽)",
                       "hint": "回复「重试」重新执行终筛前置分析"},
                out_dir="errors", name=f"{run_id}_analysis_final_var_select.json")
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        # llm_advice 写回:锁内复核上游 + 读-改-写(重读信封防覆盖并发确认),失效走失效路径
        advice_payload = {"text": advice["text"], "suggested_drop": advice["suggested_drop"],
                          "note": "仅参考建议，不构成决策"}
        return _write_advice_locked(run_id, "final_var_select", env_path, advice_payload,
                                    upstream, baseline_ts, p, line)

    def final_report(self, p):
        """最终报告(final_report,WORKFLOW 步骤,口径见 AGENT/analysis_agent.md「步骤详细口径」):
        读正式建模评估(model_train_eval)信封分 sheet 整合评估表与图,
        产出 reports/{run_id}_final_report.xlsx 与 {run_id}_final_report.json artifact,区别于 analysis 文件"""
        cfg_path = p.get("config") or f"config/runs/{p['run_id']}.json"
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            # MOCK 通路:schema 与真实实现对齐,不产 xlsx
            from tools.mocks.agent_mocks import final_report_mock
            return final_report_mock(p)
        return run_tool("tools/final_report.py", p["run_id"], "final_report", cfg_path)

    def _stub_return(self, p, message, hint):
        """协议 4.5:未实现步骤统一 tool_missing 直返,信封 step=入参步骤英文名,落 errors/"""
        out = write_artifact(
            p["run_id"], p["step"], "agents/analysis_agent.py", params=p, status="tool_missing",
            error={"code": "tool_missing", "message": message, "hint": hint},
            out_dir="errors")
        return json.dumps({"out": out, "status": "tool_missing", "summary": {}, "exit_code": 3}, ensure_ascii=False)