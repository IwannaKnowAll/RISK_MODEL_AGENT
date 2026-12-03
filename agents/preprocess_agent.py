# -*- coding: utf-8 -*-
# agents/preprocess_agent.py — 预处理 Agent(数据接入,职责见 AGENT/preprocess_agent.md)
# 以 function 形式注册供主 Agent 调用;CLI 接线真实,业务逻辑 stub
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool
from tools.common.artifact import write_artifact

#============== function 注册 ===============

@register_tool("preprocess_agent")
class PreprocessAgent(BaseTool):
    description = "预处理 Agent:数据接入。step=data_peek 数据窥探(input 必传,一次一文件);step=column_role_infer 列角色推断(需用户确认,mode=manual 走人工通路);step=pre_join_clean 拼表前清洗(特殊值转nan/日期格式化,成功产 artifact);step=data_join 宽表连接(precheck/force 可选)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["data_peek", "column_role_infer", "pre_join_clean", "data_join"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 config/runs/{run_id}.json(run 级 config)"},
            "input": {"type": "string", "description": "step=data_peek 必传:待窥探文件实际路径,一次一文件,直传 --input;多文件分别调用"},
            "mode": {"type": "string", "enum": ["auto", "manual"], "description": "step=column_role_infer 可选:auto=内部 LLM 推断(默认,通路1);manual=用户人工指定,产空角色表(通路2)"},
            "data_y": {"type": "string", "description": "step=column_role_infer 首调必传:标签文件 file_key,按 peek 信封路径回写 run 级 config"},
            "data_x": {"type": "array", "items": {"type": "string"}, "description": "step=column_role_infer 可选:指标文件 file_key 列表,默认 peek 信封其余文件"},
            "precheck": {"type": "boolean", "description": "step=data_join 可选,默认 false;true 透传 --precheck 只做快速预检"},
            "force": {"type": "boolean", "description": "step=data_join 可选,默认 false;true 透传 --force 跳过预检正式连接(须用户对话明确继续)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config") or f"config/runs/{run_id}.json"
        if step == "data_peek":
            if not p.get("input"):
                # 协议 4.5:缺参拦截由本 Agent 先落失败信封到 errors/,再返回统一状态行;主 Agent 只解析不重复落库
                out = write_artifact(
                    run_id, "data_peek", "tools/csv_peek.py", params={}, status="error",
                    error={"code": "missing_param",
                           "message": "data_peek 需要 input=待窥探文件实际路径,一次一文件",
                           "hint": "请提供待窥探文件路径(csv_peek.py缺少input参数)"},
                    out_dir="errors")
                return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
            return run_tool("tools/csv_peek.py", run_id, "data_peek", cfg, ["--input", p["input"]])
        if step == "column_role_infer":
            return self.column_role_infer(p)
        if step == "pre_join_clean":
            return run_tool("tools/data_clean.py", run_id, "pre_join_clean", cfg)
        if step == "data_join":
            extra = []
            if p.get("precheck"):
                extra.append("--precheck")
            if p.get("force"):
                extra.append("--force")
            return run_tool("tools/data_join.py", run_id, "data_join", cfg, extra or None)
        # 协议 4.5:未知步骤属非法入参,先落失败信封到 errors/ 再返回统一状态行
        out = write_artifact(
            run_id, step, "agents/preprocess_agent.py", params=p, status="error",
            error={"code": "invalid_param",
                   "message": f"未知步骤:{step}",
                   "hint": "step 须为 data_peek/column_role_infer/pre_join_clean/data_join 之一"},
            out_dir="errors")
        return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)

#============== 业务逻辑 stub ===============

    def column_role_infer(self, p):
        """列角色推断(column_role_infer,口径见 AGENT/preprocess_agent.md「步骤详细口径」):
        输入登记:首调必传 data_y(标签文件 file_key),可选 data_x(默认 peek 信封其余文件),
        按 peek 信封路径回写 run 级 config;未传且 config 未登记 → missing_param 引导提问。
        通路1(默认 mode=auto)内部 LLM 基于数据窥探(data_peek)与字典推断每列角色,
        字典缺失列标「疑似无关列」;通路2 mode=manual 产空角色表供用户人工填写。
        呈现推断表,等用户确认后写 config 并落库 column_role_infer artifact。待实现"""
        cfg_path = p.get("config") or f"config/runs/{p['run_id']}.json"
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            # MOCK 通路:确定性角色推断,协议与真实实现一致
            from tools.mocks.agent_mocks import column_role_infer_mock
            return column_role_infer_mock(p)
        # 协议 4.5:stub 未实现,先落 tool_missing 失败信封到 errors/ 再返回统一状态行
        out = write_artifact(
            p["run_id"], "column_role_infer", "agents/preprocess_agent.py", params=p, status="tool_missing",
            error={"code": "tool_missing",
                   "message": "列角色推断待实现",
                   "hint": "补齐列角色推断实现后再继续"},
            out_dir="errors")
        return json.dumps({"out": out, "status": "tool_missing", "summary": {}, "exit_code": 3}, ensure_ascii=False)