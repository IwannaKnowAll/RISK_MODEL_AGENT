# -*- coding: utf-8 -*-
# tests/test_llm_client.py — 内部 LLM 客户端契约单测:use_raw_api 仅支持全流(stream=True 且非 delta),
# fake 复刻 qwen-agent base.py 断言,防止 stream=False 回归;不发真实网络请求
import pytest

from agents import llm_client


class _FakeLLM:
    """复刻 qwen-agent use_raw_api 约束:非全流直接断言失败;全流按累积列表逐块 yield"""

    def __init__(self, chunks):
        self.chunks = chunks
        self.kwargs = None

    def chat(self, messages, stream=False, delta_stream=False, **kwargs):
        assert stream and not delta_stream, "`use_raw_api` only support full stream!!!"
        self.kwargs = {"stream": stream, "delta_stream": delta_stream}

        def gen():
            for c in self.chunks:
                yield c

        return gen()


def test_call_llm_uses_full_stream(monkeypatch):
    """call_llm 必须走全流并取末块完整内容(stream=False 会触发框架断言)"""
    fake = _FakeLLM([
        [{"role": "assistant", "content": "部分"}],
        [{"role": "assistant", "content": "部分完整回复"}],
    ])
    monkeypatch.setattr(llm_client, "get_chat_model", lambda cfg: fake)
    assert llm_client.call_llm([{"role": "user", "content": "hi"}]) == "部分完整回复"
    assert fake.kwargs == {"stream": True, "delta_stream": False}


def test_call_llm_list_content_joined(monkeypatch):
    """多模态分片形态:list 分片拼接全部 text"""
    fake = _FakeLLM([[{"role": "assistant", "content": [
        {"text": "甲"}, {"image": "x"}, {"text": "乙"}]}]])
    monkeypatch.setattr(llm_client, "get_chat_model", lambda cfg: fake)
    assert llm_client.call_llm([{"role": "user", "content": "hi"}]) == "甲乙"