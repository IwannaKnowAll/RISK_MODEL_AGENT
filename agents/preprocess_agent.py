# -*- coding: utf-8 -*-
# agents/preprocess_agent.py — 预处理 Agent(阶段一 数据接入,职责见 AGENT/preprocess_agent.md)
# 以 function 形式注册供主 Agent 调用;CLI 接线真实,业务逻辑 stub
import json
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool

#============== function 注册 ===============

@register_tool("preprocess_agent")
class PreprocessAgent(BaseTool):
    description = "预处理 Agent:阶段一数据接入。step=data_peek 数据窥探(必传 input=file_key,一次一文件,三个输入文件需分别调用三次);step=column_role_infer 列角色推断(需用户确认);step=pre_join_clean 拼表前清洗(特殊值转nan/日期格式化,不落artifact);step=data_join 宽表连接"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["data_peek", "column_role_infer", "pre_join_clean", "data_join"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 config/default_config.json"},
            "input": {"type": "string", "enum": ["dict_file", "data_x", "data_y"], "description": "data_peek 专用:待窥探文件的 file_key,Agent 自动从 config 解析实际路径"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config", "config/default_config.json")
        if step == "data_peek":
            key = p.get("input")
            if key not in ("dict_file", "data_x", "data_y"):
                return json.dumps({"status": "error", "error": {
                    "code": 2, "message": f"data_peek 的 input 非法: {key}",
                    "hint": "input 须为 dict_file/data_x/data_y 之一(file_key),一次一文件,三文件分别调用"}},
                    ensure_ascii=False)
            path = json.loads(Path(cfg).read_text(encoding="utf-8"))["data"][key]
            return run_tool("tools/csv_peek.py", run_id, cfg, input_path=path)
        if step == "column_role_infer":
            return self.column_role_infer(p)
        if step == "pre_join_clean":
            return run_tool("tools/data_clean.py", run_id, cfg)
        if step == "data_join":
            return run_tool("tools/data_join.py", run_id, cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 业务逻辑 stub ===============

    def column_role_infer(self, p):
        """1.2 列角色推断(文档 §4.1.2):基于数据窥探(data_peek)与字典推断每列角色,
        字典缺失列标「疑似无关列」,呈现推断表,等用户确认后写 config 并落库 column_role_infer artifact。待实现"""
        raise NotImplementedError("列角色推断待实现")