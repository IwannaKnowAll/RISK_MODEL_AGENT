# -*- coding: utf-8 -*-
# agents/llm_client.py — 工具 Agent 内部 LLM 客户端(LLM 节点,如列角色推断 column_role_infer)
# LLM_config 自 main.py 抽出,主 Agent 与工具 Agent 共用同一连接配置;call_llm 纯文本对话,不带工具协议
# token 用量:逐次真实 API 调用追加 workspace/{run_id}/token_usage.json(run 级,不入 artifacts 信封)
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qwen_agent.llm import get_chat_model

import agents.llm_oai  # noqa: F401 注册 oai_toolfix(工具结果消息字段修正 + usage 采集)

# ============== LLM 配置 ===============

LLM_config = {  # LLM 连接配置:模型名/服务地址/API Key,供主 Agent 装配与内部 LLM 节点共用
    "model_type": "oai_toolfix",                         # 自定义 LLM 类型:修正工具结果消息 tool_call_id 字段
    "model": "deepseek-flash",                           # 模型名,如 qwen-max
    "model_server": "https://api.deepseek.com",          # 兼容 OpenAI 协议的服务地址
    "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),   # API Key,读 Mac 环境变量,禁止明文写入代码
    "generate_cfg": {"use_raw_api": True},               # 走 OpenAI 原生 tools 协议,避免 DeepSeek DSML 文本模板不被识别
}

# ============== token 用量落盘 ===============

_USAGE_LOCK = threading.Lock()  # 主对话线程与异步前置分析线程并发追加,串行化读-改-写


def record_token_usage(run_id, category, node, model, prompt_tokens, completion_tokens):
    """逐条追加一次真实 API 调用用量到 workspace/{run_id}/token_usage.json,原子写(tmp+os.replace)。
    category:param_parse/tools_call/node_infer/other;node:node_infer 的节点键,其余 None"""
    rec = {"time": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
           "category": category, "node": node, "model": model,
           "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}
    path = Path("workspace") / run_id / "token_usage.json"
    with _USAGE_LOCK:
        records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        records.append(rec)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)


# ============== 内部 LLM 调用 ===============

def call_llm(messages, run_id=None, category=None, node=None):
    """同步调用一次 LLM:messages 为 [{role, content}] 列表,返回最终回复文本(str)。
    仅做语义归属等文本任务,数值计算一律走 tools/(红线 3.1)。
    run_id 非空则记录 token 用量(category/node 显式归属);CLI 无归属上下文不记录。
    use_raw_api=True 时框架仅支持全流(stream=True 且非 delta),消费生成器取末块完整内容"""
    llm = get_chat_model(LLM_config)  # 按配置实例化 LLM(oai_toolfix 已注册)
    if run_id:
        llm.on_usage = lambda usage, _hti, _hto: record_token_usage(
            run_id, category, node, LLM_config["model"],
            usage["prompt_tokens"], usage["completion_tokens"])
    responses = None
    for chunk in llm.chat(messages=messages, stream=True):  # 全流:每块为累积完整消息列表
        responses = chunk
    content = responses[-1]["content"]  # 末块末条 assistant 消息内容
    if isinstance(content, list):  # 多模态分片形态:拼接全部 text 分片
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content