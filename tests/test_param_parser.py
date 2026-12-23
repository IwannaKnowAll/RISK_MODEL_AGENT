# -*- coding: utf-8 -*-
# tests/test_param_parser.py — 自然语言入参解析器单测(call_llm 打桩,零真实 LLM 调用)
import json

import pytest

from agents import param_parser


def _stub_llm(monkeypatch, text):
    """call_llm 桩:固定返回文本,记录 messages 供上下文断言"""
    captured = {}

    def fake(messages, **kwargs):  # 兼容 run_id/category 归属 kwargs
        captured["messages"] = messages
        return text

    monkeypatch.setattr(param_parser, "call_llm", fake)
    return captured


def _parse(query="窥探 data/a.csv"):
    return param_parser.parse_query(
        query, {"state": "pending", "step": "data_peek"},
        {"data_peek": {"data_peek": {"input": "<待窥探文件路径>"}}},
        {"data_peek": ["input"]}, ["上一轮对话:文件清单 f1.txt"])


def test_parse_params_and_context(monkeypatch):
    """合法输出原样返回;上下文含用户原话/状态机定位/模板注册表/必填键表/近期对话"""
    cap = _stub_llm(monkeypatch, '{"intent": "params", "params": {"data_peek": {"input": "data/a.csv"}}}')
    r = _parse()
    assert r == {"intent": "params", "params": {"data_peek": {"input": "data/a.csv"}}}
    user_ctx = json.loads(cap["messages"][1]["content"])
    assert user_ctx["用户原话"] == "窥探 data/a.csv"
    assert user_ctx["状态机定位"]["step"] == "data_peek"
    assert "data_peek" in user_ctx["命令模板注册表"]
    assert user_ctx["必填键表"] == {"data_peek": ["input"]}
    assert user_ctx["近期对话"] == ["上一轮对话:文件清单 f1.txt"]
    assert "禁止猜路径" in cap["messages"][0]["content"]  # 抽取纪律入系统提示


def test_parse_code_fence_stripped(monkeypatch):
    """markdown 代码围栏包裹的 JSON 归一化后可解析"""
    _stub_llm(monkeypatch, '```json\n{"intent": "chat", "params": {}}\n```')
    assert _parse() == {"intent": "chat", "params": {}}


def test_parse_invalid_intent_raises(monkeypatch):
    """intent 非法枚举 → ValueError,不做兜底"""
    _stub_llm(monkeypatch, '{"intent": "hack", "params": {}}')
    with pytest.raises(ValueError):
        _parse()


def test_parse_non_json_raises(monkeypatch):
    """输出非 JSON → 抛错(json.JSONDecodeError 属 ValueError),错误直接呈现"""
    _stub_llm(monkeypatch, "我理解了你的意思")
    with pytest.raises(ValueError):
        _parse()


def test_parse_params_not_dict_raises(monkeypatch):
    """params 非 dict → ValueError"""
    _stub_llm(monkeypatch, '{"intent": "params", "params": []}')
    with pytest.raises(ValueError):
        _parse()


def test_system_forbids_numbered_reference():
    """SYSTEM 纪律锁(防回归):禁编号指代步骤 + 重跑/模糊指代非放行须判 chat 澄清(S7 真实 LLM 缺陷修复)"""
    assert "禁止编号指代步骤" in param_parser.SYSTEM
    assert "重跑第9步" in param_parser.SYSTEM
    assert "不是对当前步的放行" in param_parser.SYSTEM