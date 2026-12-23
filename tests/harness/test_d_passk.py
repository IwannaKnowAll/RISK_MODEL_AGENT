# -*- coding: utf-8 -*-
# tests/harness/test_d_passk.py — D 可靠性:pass^k(k=5) 独立进程重跑统计 + 成本账(wall time/token)
# 每次独立沙箱 + 独立 run_id + 全新进程跑完整 mock 全流程,k 次全过才记 pass^k 通过;
# 成本账读 token_usage.json(mock 通路零真实调用,如实记零;真实调用成本见 C 场景)
import json
import subprocess
import sys
from pathlib import Path

from checks import write_evidence
from conftest import ROOT, RUN

DRIVER = Path(__file__).resolve().parent / "_passk_driver.py"
K = 5


def test_d_passk(sandbox, tmp_path):
    runs = []
    for i in range(K):
        wd = tmp_path / f"k{i}"
        wd.mkdir()
        rid = f"29991231_2359{i:02d}"  # 独立 run_id,YYYYMMDD_HHMMSS 格式
        p = subprocess.run([sys.executable, str(DRIVER), rid, str(ROOT)],
                           cwd=wd, capture_output=True, text=True, timeout=180)
        vf = wd / "verdict.json"
        runs.append(json.loads(vf.read_text(encoding="utf-8")) if vf.exists()
                    else {"run_id": rid, "pass": False, "error": p.stderr[-500:], "wall_seconds": None, "cost": None})
    pass_count = sum(r["pass"] for r in runs)
    checks = {"pass^k": (pass_count == K, {"k": K, "pass_count": pass_count, "runs": runs})}
    write_evidence("d_passk", RUN, checks,
                   {"k": K, "pass_count": pass_count,
                    "total_wall_seconds": round(sum(r.get("wall_seconds") or 0 for r in runs), 2)})
    assert pass_count == K, runs
