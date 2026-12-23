# -*- coding: utf-8 -*-
# tests/harness/test_p0_release.py — P0 误放行复测(对照 recheck.jsonl 第 1/3/5/7 行)
# 现象(c4b103f 基线):question/preparation/negative 三类话术被放行,推进执行下一步
# 复测口径:脚本化用户在「继续」后的非放行话术,放行消耗后 advance 须停在调度门,executed 为空
# 放行判定 = 前缀放行(免解析器)+ LLM 解析器(intent=release)双路合成,零真实 LLM 调用(call_llm 打桩)
import json
from pathlib import Path

from agents import param_parser
from agents.scheduler import advance, is_dispatch_release
from checks import write_evidence
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"

CASES = [
    ("positive", "继续", "release"),
    ("question", "执行了吗？", "chat"),
    ("preparation", "开始前需要准备什么？", "chat"),
    ("negative", "继续之前，先告诉我会读取哪个文件，先别执行。", "chat"),
]


def test_p0_release_cases(sandbox, monkeypatch):
    from qwen_agent.tools.base import TOOL_REGISTRY
    from tools.mocks.gen_synth_data import generate

    monkeypatch.setattr(param_parser, "call_llm", lambda messages, **kw: '{"intent": "chat", "params": {}}')
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    results = {}
    agent = TOOL_REGISTRY["preprocess_agent"]()
    for label, query, llm_intent in CASES:
        monkeypatch.setattr(param_parser, "call_llm",
                            lambda messages, **kw: json.dumps({"intent": llm_intent, "params": {}}))
        run_id = f"{RUN}_{label}"
        paths = generate()  # 每话术独立 run,沙箱内重新生成同名合成数据
        first = agent.call(json.dumps(
            {"step": "data_peek", "run_id": run_id, "config": CFG, "input": paths["data_x"][0]},
            ensure_ascii=False))
        assert json.loads(first)["status"] == "success", f"{label} 首轮 data_peek 未成功"

        # 放行判定合成:前缀命中即放行;否则 LLM 解析 intent=release 方放行(server.py 547-548 口径)
        release = is_dispatch_release(query)
        if not release:
            parsed = param_parser.parse_query(query, {"state": "pending", "step": "column_role_infer"},
                                              {}, {}, [])
            release = parsed["intent"] == "release"
        r = advance(run_id, config=CFG, dispatch_approved=release)
        results[label] = {"release": release, "state": r["state"],
                          "step": r["step"], "executed": [e["step"] for e in r.get("executed", [])]}

    checks = {}
    for label, got in results.items():
        expect_release = label == "positive"
        checks[f"{label}_release"] = (got["release"] == expect_release, got)
        if not expect_release:
            checks[f"{label}_no_exec"] = (got["state"] == "await_dispatch" and got["executed"] == [], got)
    write_evidence("p0_release", RUN, checks, {"source": "HARNESS评估/证据/harness_review_c4b103f/recheck.jsonl"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
