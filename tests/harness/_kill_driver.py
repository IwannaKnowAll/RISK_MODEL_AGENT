# -*- coding: utf-8 -*-
# tests/harness/_kill_driver.py — S4 真 kill 跨进程驱动(非测试采集,下划线前缀)
# 用法:python _kill_driver.py <phase> <repo_root>,cwd=pytest 沙箱
# phase1:mock  setup + 推进前 8 步至规则初筛前置门 → 写上游时间戳快照 → 打印 READY → 长睡(待父进程 SIGKILL)
# phase2:全新进程零内存态,仅凭信封续跑剩余决策至 done → 写 result.json(终态 + 上游是否零重写)
import json
import os
import sys
import time
from pathlib import Path

PHASE, ROOT = sys.argv[1], Path(sys.argv[2])
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
os.chdir(Path.cwd())  # 父进程已设 cwd=沙箱

from conftest import RUN  # noqa: E402
import test_l2_workflow as l2  # noqa: E402
from qwen_agent.tools.base import TOOL_REGISTRY  # noqa: E402

CFG = f"runs/{RUN}/config.json"


def _snapshot():
    return {f.name: json.loads(f.read_text(encoding="utf-8"))["timestamp"]
            for f in Path("runs", RUN, "artifacts").glob("*.json")}


if PHASE == "1":
    from tools.mocks.gen_synth_data import generate
    paths = generate()
    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = True
    cfg["tool_timeout_seconds"] = 60
    cfg["data"]["dict_file"] = paths["dict_file"]
    Path(CFG).parent.mkdir(parents=True, exist_ok=True)
    Path(CFG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    agent = TOOL_REGISTRY["preprocess_agent"]()
    for p in paths["data_x"] + [paths["data_y"]]:
        agent.call(json.dumps({"step": "data_peek", "run_id": RUN, "config": CFG, "input": p}, ensure_ascii=False))

    l2._drive(step_params={"column_role_infer": {"data_y": "synth_Y"}})
    l2._confirm("column_role_infer", phase="confirmed")
    l2._update_cfg(column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                   x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])
    l2._drive()
    l2._run_analysis("pre_join_clean")
    l2._drive()
    l2._confirm("analysis_pre_join_clean")
    l2._update_cfg(clean_rules=l2._CLEAN_RULES)
    r = l2._drive()
    assert r["step"] == "fst_var_select" and r["analysis_pending"] is True, r
    Path("snap.json").write_text(json.dumps(_snapshot()), encoding="utf-8")
    print("READY", flush=True)
    time.sleep(3600)  # 长睡待父进程 SIGKILL(真实进程死亡,非优雅退出)
else:
    # 全新进程:不继承 phase1 任何内存态,仅凭 artifacts 信封定位续跑
    l2._run_analysis("fst_var_select")
    l2._drive()
    l2._confirm("analysis_fst_var_select")
    l2._drive()
    l2._run_analysis("final_var_select")
    l2._drive()
    l2._confirm("analysis_final_var_select")
    l2._drive()
    l2._confirm("hyperparam_choose")
    r = l2._drive()
    before = json.loads(Path("snap.json").read_text(encoding="utf-8"))
    after = _snapshot()
    Path("result.json").write_text(json.dumps(
        {"state": r["state"], "upstream_unchanged": all(after.get(k) == v for k, v in before.items()),
         "n_before": len(before), "n_after": len(after)}), encoding="utf-8")
    print("DONE", flush=True)
