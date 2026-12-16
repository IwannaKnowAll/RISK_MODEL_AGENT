# -*- coding: utf-8 -*-
# agents/llm_oai.py — LLM 适配层:修复 qwen-agent 0.0.34 原生工具协议的消息字段 bug + token usage 采集
# 框架把工具结果消息的关联字段写成 id,OpenAI 协议要求 tool_call_id,导致第二轮回传 422
# 消息转换仅重写一步,其余行为与官方 TextChatAtOAI 一致;
# usage 采集:包装 _chat_complete_create 注入 stream_options 取回真实 usage(框架默认丢弃流式末块 usage)
from qwen_agent.llm.base import register_llm
from qwen_agent.llm.oai import TextChatAtOAI


@register_llm("oai_toolfix")
class TextChatAtOAIToolFix(TextChatAtOAI):
    """工具结果消息字段修正:id → tool_call_id;并逐次真实 API 调用拦截 usage"""

    def __init__(self, cfg=None):
        super().__init__(cfg)
        self.on_usage = None    # usage 回调 fn(usage, has_tool_input, has_tool_output),由调用方设置;None 不回调
        self.last_usage = None  # 最近一次调用 usage {"prompt_tokens","completion_tokens"};服务未返回则 None
        raw_create = self._chat_complete_create  # 官方 __init__ 内实例属性闭包,此处包装

        def create_with_usage(*args, **kwargs):
            messages = kwargs.get("messages") or []
            has_tool_input = any(m.get("role") == "tool" for m in messages)  # 输入含工具结果消息
            if kwargs.get("stream"):
                # 流式:显式请求末块携带 usage(OpenAI 协议 stream_options)
                opts = dict(kwargs.get("stream_options") or {})
                opts["include_usage"] = True
                kwargs["stream_options"] = opts
                return self._stream_with_usage(raw_create(*args, **kwargs), has_tool_input)
            response = raw_create(*args, **kwargs)
            has_tool_output = bool(getattr(response.choices[0].message, "tool_calls", None))
            self._record_usage(getattr(response, "usage", None), has_tool_input, has_tool_output)
            return response

        self._chat_complete_create = create_with_usage

    def _stream_with_usage(self, response, has_tool_input):
        """包装流式生成器:chunk 原样透传;末块(choices 空)取真实 usage,流耗尽后记录。
        重试逐次计:每次 API 调用各经一次本包装"""
        has_tool_output = False
        usage = None
        for chunk in response:
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if chunk.choices and getattr(chunk.choices[0].delta, "tool_calls", None):
                has_tool_output = True  # 输出含工具调用
            yield chunk
        self._record_usage(usage, has_tool_input, has_tool_output)

    def _record_usage(self, usage, has_tool_input, has_tool_output):
        """usage 缺失或字段不全:不记录不编造;有值则存 last_usage 并触发回调"""
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        if pt is None or ct is None:
            self.last_usage = None
            return
        rec = {"prompt_tokens": pt, "completion_tokens": ct}
        self.last_usage = rec
        if self.on_usage:
            self.on_usage(rec, has_tool_input, has_tool_output)

    def convert_messages_to_dicts(self, messages):
        msgs = super().convert_messages_to_dicts(messages)  # 官方转换结果
        fixed = []  # 修正后的消息列表
        for m in msgs:
            if m.get("role") == "tool":
                fixed.append({
                    "role": "tool",
                    "content": m.get("content", ""),
                    "tool_call_id": m.get("id", "1"),  # 框架误写为 id,此处改为协议标准字段
                    "name": m.get("name", ""),
                })
            else:
                fixed.append(m)
        return fixed