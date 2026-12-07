# -*- coding: utf-8 -*-
# agents/analysis_agent.py — 分析 Agent(任意阶段,职责见 AGENT/analysis_agent.md)
# 只读 artifacts/ 与宽表,输出分析建议,不做数值计算;结论落库 {run_id}_analysis_<步骤英文名>.json
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool
from tools.common.artifact import write_artifact

#============== function 注册 ===============

@register_tool("analysis_agent")
class AnalysisAgent(BaseTool):
    description = "分析 Agent:任意阶段只读 artifacts/ 与宽表,对中间过程与最终结果输出分析建议,不做数值计算,结论落库 analysis 产物;初筛前置分析(step=fst_var_select):调 tools/fst_var_select.py --analyze 产 IV/PSI 分位分箱分析文件供用户定阈值参考;另执行 WORKFLOW 步骤最终报告(final_report),读正式建模评估(model_train_eval)信封分 sheet 整合评估表与图,产出 reports/{run_id}_final_report.xlsx 与报告 artifact"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "description": "待分析的步骤英文名,如 iv_decay_stats、model_train_eval;fst_var_select 执行初筛前置分析;final_report 执行最终报告"},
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
        step=fst_var_select 走初筛前置分析分支;step=final_report 走最终报告分支。其余待实现"""
        if p["step"] == "final_report":
            return self.final_report(p)
        if p["step"] == "fst_var_select":
            return self.fst_pre_analysis(p)
        return self._stub_return(p, "分析建议待实现", "补齐分析建议实现后再继续")

    def fst_pre_analysis(self, p):
        """初筛前置分析(口径见 AGENT/analysis_agent.md「步骤详细口径」):
        调 tools/fst_var_select.py --analyze 产 {run_id}_analysis_fst_var_select.json(IV/PSI 分位分箱表),
        供用户定阈值参考;用户确认写回 user_confirmed=true 后,筛选 Agent 才执行初筛"""
        cfg_path = p.get("config") or f"config/runs/{p['run_id']}.json"
        return run_tool("tools/fst_var_select.py", p["run_id"], "fst_var_select", cfg_path,
                        extra_args=["--analyze"])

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