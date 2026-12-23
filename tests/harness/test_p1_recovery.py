# -*- coding: utf-8 -*-
# tests/harness/test_p1_recovery.py — P1 多文件恢复复测(对照 queue.jsonl 第 11-17 行)
# 现象(c4b103f 基线):多文件窥探时缺 B → data_peek 停 → restore_b_retry 报「当前步骤无失败信封:列角色推断」
# 复测口径:逐文件登记(a → 放行 → b → 放行),b 为坏数据失败停在 data_peek
# 恢复:重新登记 b 修复文件 → 放行 → 推进到 column_role_infer,不重跑 a
import json
from pathlib import Path

from agents.scheduler import advance
from checks import write_evidence
from conftest import ROOT, RUN

CFG = f"runs/{RUN}/config.json"


def test_p1_multi_file_recovery(sandbox):
    from qwen_agent.tools.base import TOOL_REGISTRY
    from tools.mocks.gen_synth_data import generate

    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    agent = TOOL_REGISTRY["preprocess_agent"]()
    run_id = RUN

    # 登记 a 文件(data_x[0])→ 放行 → data_peek a 成功,停在 column_role_infer
    r1 = advance(run_id, config=CFG, step_params={"data_peek": {"input": paths["data_x"][0]}},
                 dispatch_approved=True)
    assert r1["state"] == "await_dispatch" and r1["step"] == "column_role_infer", r1

    # 登记 b 文件(data_x[1])→ 放行前删 b 文件制造坏数据
    Path(paths["data_x"][1]).unlink()
    r2 = advance(run_id, config=CFG, step_params={"data_peek": {"input": paths["data_x"][1]}},
                 dispatch_approved=True, rerun_step="data_peek")
    # b 失败:data_peek 停,executed 含 data_peek
    assert r2["state"] == "stopped" and r2["step"] == "data_peek", r2
    assert [e["step"] for e in r2["executed"]] == ["data_peek"], r2

    # 恢复:重建 b 文件,重新登记,放行 → 只补 b 不重跑 a
    from tools.mocks.gen_synth_data import generate as _gen
    _gen()
    r3 = advance(run_id, config=CFG, step_params={"data_peek": {"input": paths["data_x"][1]}},
                 dispatch_approved=True, rerun_step="data_peek")
    # 恢复后推进到 column_role_infer(两文件均已窥探)
    assert r3["state"] == "await_dispatch" and r3["step"] == "column_role_infer", r3

    peek_env = json.loads(Path("runs", run_id, "artifacts", f"{run_id}_data_peek.json").read_text(encoding="utf-8"))
    checks = {
        "a_success": (r1["step"] == "column_role_infer", r1),
        "b_fail_stopped_at_peek": (r2["state"] == "stopped" and r2["step"] == "data_peek", r2),
        "recovery_to_column_role": (r3["step"] == "column_role_infer", r3),
        "peek_envelope_success": (peek_env["status"] == "success", peek_env["status"]),
    }
    write_evidence("p1_recovery", run_id, checks, {"source": "HARNESS评估/证据/harness_eval_v1/queue.jsonl"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
