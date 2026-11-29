# -*- coding: utf-8 -*-
# agents/trace.py — 调度消息流旁路落库(前端观测台数据源)
# 只记录不计算:主 Agent 每轮消息流中定稿的消息逐条 append 到 logs/{run_id}_trace.jsonl
# 事件字段:timestamp、kind(user/assistant/function_call/tool_result)、role、name、content、function_call
import json
from datetime import datetime
from pathlib import Path

LOG_DIR = Path("logs")


def trace_path(run_id):
    """本 run 的调度日志路径 logs/{run_id}_trace.jsonl"""
    return LOG_DIR / f"{run_id}_trace.jsonl"


def append_event(run_id, event):
    """逐事件 append 一行 JSON(UTF-8),自动补 timestamp"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": datetime.now().astimezone().isoformat(timespec="seconds"), **event}
    with open(trace_path(run_id), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_trace(run_id):
    """读取本 run 全部调度事件,文件不存在返回空列表"""
    p = trace_path(run_id)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]