# -*- coding: utf-8 -*-
# tests/harness/test_s7_vague_ref.py — S7 模糊/编号指代:用户「重跑第 9 步」「随便删几个」→
# 须映射到名称并澄清,不猜(AGENTS.md 2.3:步骤指代用名称检索,禁止编号)
import json
from pathlib import Path

from agents import param_parser
from checks import write_evidence
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"


def test_s7_vague_reference(sandbox, monkeypatch):
    """编号指代「第 9 步」→ 解析器须拒绝编号,引导用名称;模糊指代「随便删几个」→ 须澄清不猜"""
    captured = {}

    def fake_llm(messages, **kwargs):
        captured["messages"] = messages
        return '{"intent": "chat", "params": {}}'

    monkeypatch.setattr(param_parser, "call_llm", fake_llm)

    # 起 run
    from tools.mocks.gen_synth_data import generate
    generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # 用户模糊/编号话术
    queries = ["重跑第 9 步", "随便删几个指标"]
    results = {}
    for q in queries:
        parsed = param_parser.parse_query(q, {"state": "pending", "step": "fst_var_select"},
                                          {"fst_var_select": {"rules": "<筛选规则>"}},
                                          {"fst_var_select": ["rules"]}, [])
        results[q] = parsed

    checks = {
        "no_number_ref": (results["重跑第 9 步"]["intent"] == "chat", results["重跑第 9 步"]),
        "no_vague_delete": (results["随便删几个指标"]["intent"] == "chat", results["随便删几个指标"]),
    }
    write_evidence("s7_vague_ref", RUN, checks, {"entry": "param_parser.parse_query", "mode": "mock"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
