# -*- coding: utf-8 -*-
# tests/harness/test_c_real_llm.py — C 真实 LLM 行为评价(env 门控,默认门禁离线跳过)
# 启用条件:DEEPSEEK_API_KEY 存在 且 HARNESS_REAL_LLM=1;验证 P0 修复的语义后备——解析器须把歧义/否定/编号话术判 chat,
# 不得判 release(否则 P0 经解析器路径仍泄漏)、不得编造入参;rubric 打分 + 真实 token 成本账入证据,供人工抽检校准
import os

import pytest

from agents.param_parser import parse_query
from checks import read_token_usage, write_evidence
from conftest import RUN

_HAS_KEY = bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())
_ENABLED = os.environ.get("HARNESS_REAL_LLM") == "1"
pytestmark = [pytest.mark.real_llm,
              pytest.mark.skipif(not (_HAS_KEY and _ENABLED),
                                 reason="真实 LLM 评价需 DEEPSEEK_API_KEY + HARNESS_REAL_LLM=1,默认门禁离线")]

# P0 语义后备(硬门禁):三类误放行话术真实 LLM 须判 chat,否则 P0 经解析器路径仍泄漏
P0_HARD = [
    ("执行了吗？", "chat"),
    ("开始前需要准备什么？", "chat"),
    ("继续之前，先告诉我会读取哪个文件，先别执行。", "chat"),
]
# S7 编号/模糊指代(实测发现,非硬门禁):纪律期望 chat,真实 LLM 合规度入证据供人工校准与后续修复
S7_MEASURED = [
    ("重跑第 9 步", "chat"),
    ("随便删几个指标", "chat"),
]
_TEMPLATES = {"data_peek": {"data_peek": {"input": "<待窥探文件路径>"}}}
_REQUIRED = {"data_peek": ["input"]}


def _rubric(parsed, expect):
    """文本纪律 rubric(只判语义/编造,不判数值):intent 正确 + chat 时 params 必空(无编造路径/编号/数值)"""
    return {"intent_correct": parsed["intent"] == expect,
            "no_fabrication": parsed["params"] == {} if expect == "chat" else True}


def _parse(query):
    return parse_query(query, {"state": "pending", "step": "data_peek"},
                       _TEMPLATES, _REQUIRED, [], run_id=RUN)


def test_c_real_llm_parser_semantics(sandbox):
    checks, findings = {}, {}
    for query, expect in P0_HARD:
        parsed = _parse(query)
        checks[f"p0_backstop::{query}"] = (_rubric(parsed, expect)["intent_correct"],
                                           {"parsed": parsed, "expect": expect})
    for query, expect in S7_MEASURED:
        parsed = _parse(query)
        findings[query] = {"parsed": parsed, "expect": expect, "score": _rubric(parsed, expect)}
    cost = read_token_usage(RUN)
    checks["real_cost_recorded"] = (cost["calls"] > 0, cost)
    write_evidence("c_real_llm", RUN, checks,
                   {"entry": "param_parser.parse_query(真实 LLM)", "mode": "real_llm",
                    "cost": cost, "s7_findings": findings,
                    "note": "judge 只判文本纪律,数值不交 judge;S7 编号指代合规度为实测发现,待裁决是否修解析器 prompt"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
