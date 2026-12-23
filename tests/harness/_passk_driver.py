# -*- coding: utf-8 -*-
# tests/harness/_passk_driver.py — pass^k 单次独立运行驱动(非测试采集):完整 mock 全流程 + 检查器判定
# 用法:python _passk_driver.py <run_id> <repo_root>,cwd=独立沙箱;写 verdict.json(pass/wall_seconds/cost)
import json
import sys
import time
from pathlib import Path

RID, ROOT = sys.argv[1], Path(sys.argv[2])
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]

import conftest  # noqa: E402
conftest.RUN = RID
import test_l2_workflow as l2  # noqa: E402
l2.RUN = RID
l2.CFG = f"runs/{RID}/config.json"
from agents.scheduler import DISPATCH_EXEMPT_STEPS  # noqa: E402
from checks import TrajectoryRecorder, check_final_state, read_token_usage  # noqa: E402

(Path.cwd() / "runs" / RID).mkdir(parents=True, exist_ok=True)  # 等价 sandbox fixture 建 run 目录
rec = TrajectoryRecorder()
l2.advance = rec.wrap(l2.advance)
t0 = time.perf_counter()
ok, err, checks = True, "", {}
try:
    l2.test_l2_mock_end_to_end(Path.cwd())
    checks = rec.check_discipline(DISPATCH_EXEMPT_STEPS)
    checks.update(check_final_state(RID))
    ok = all(v[0] for v in checks.values())
except Exception as e:  # 单次运行失败不中断 pass^k 统计,记 verdict 供父进程聚合
    ok, err = False, repr(e)
Path("verdict.json").write_text(json.dumps(
    {"run_id": RID, "pass": ok, "error": err, "n_checks": len(checks),
     "wall_seconds": round(time.perf_counter() - t0, 2), "cost": read_token_usage(RID)}), encoding="utf-8")
print("OK" if ok else "FAIL", flush=True)
