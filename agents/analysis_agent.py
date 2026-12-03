# -*- coding: utf-8 -*-
# agents/analysis_agent.py — 分析 Agent(任意阶段,职责见 AGENT/analysis_agent.md)
# 只读 artifacts/ 与宽表,输出分析建议,不做数值计算;结论落库 {run_id}_analysis_<步骤英文名>.json
import json

from qwen_agent.tools.base import BaseTool, register_tool

#============== function 注册 ===============

@register_tool("analysis_agent")
class AnalysisAgent(BaseTool):
    description = "分析 Agent:任意阶段只读 artifacts/ 与宽表,对中间过程与最终结果输出分析建议,不做数值计算,结论落库 analysis 产物;另执行 WORKFLOW 步骤最终报告(final_report),产出报告 artifact(占位,schema 待定义)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "description": "待分析的步骤英文名,如 iv_decay_stats、model_train_eval;或 final_report 执行最终报告"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        return self.analyze(p)

#============== 业务逻辑 stub ===============

    def analyze(self, p):
        """读取指定步骤 artifact 与宽表,输出分析建议并落库
        {run_id}_analysis_<步骤英文名>.json,供最终报告引用;
        step=final_report 时走最终报告分支。待实现"""
        if p["step"] == "final_report":
            return self.final_report(p)
        raise NotImplementedError("分析建议待实现")

    def final_report(self, p):
        """最终报告(final_report,WORKFLOW 步骤,口径见 AGENT/analysis_agent.md【职责边界】):
        汇总各步骤产物与各分析结论,产出 {run_id}_final_report.json artifact,
        区别于 analysis 文件。占位:schema 细节待定义,见 todo_list.md。待实现"""
        raise NotImplementedError("最终报告待实现,schema 待定义见 todo_list.md")