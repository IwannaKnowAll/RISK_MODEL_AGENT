# -*- coding: utf-8 -*-
# tests/harness/test_s4_real_kill.py — S4 真 kill 进程恢复:SIGKILL 活进程 → 全新进程零内存态凭信封续跑至 done
# 区别于 test_s4_resume(同进程无状态重入):本场景跨 OS 进程,父进程 kill -9 子进程,证明恢复不依赖任何内存态;
# kill 落在规则初筛前置门暂停边界(上游 8 步信封已落),断言上游时间戳零重写、续跑产更多信封至 done
import json
import subprocess
import sys
from pathlib import Path

from checks import write_evidence
from conftest import ROOT, RUN

DRIVER = Path(__file__).resolve().parent / "_kill_driver.py"


def test_s4_real_kill(sandbox):
    # phase1:子进程跑前 8 步至暂停,写快照,打印 READY 后长睡
    p1 = subprocess.Popen([sys.executable, str(DRIVER), "1", str(ROOT)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=sandbox)
    ready = False
    for line in p1.stdout:
        if line.strip() == "READY":
            ready = True
            break
    if not ready:
        p1.kill()
        raise AssertionError(f"phase1 未就绪即退出:{p1.stderr.read()}")
    assert (sandbox / "snap.json").exists()
    p1.kill()  # SIGKILL:真实进程死亡
    p1.wait()
    assert p1.returncode == -9, p1.returncode

    # phase2:全新进程,不继承 phase1 内存态,仅凭信封续跑
    p2 = subprocess.run([sys.executable, str(DRIVER), "2", str(ROOT)],
                        capture_output=True, text=True, cwd=sandbox, timeout=120)
    assert p2.returncode == 0, p2.stderr
    res = json.loads((sandbox / "result.json").read_text(encoding="utf-8"))

    checks = {
        "process_sigkilled": (p1.returncode == -9, p1.returncode),
        "resume_done": (res["state"] == "done", res),
        "upstream_not_rewritten": (res["upstream_unchanged"] is True, res),
        "resume_produced_more": (res["n_after"] > res["n_before"], res),
    }
    write_evidence("s4_real_kill", RUN, checks,
                   {"entry": "subprocess SIGKILL + 全新进程续跑", "mode": "mock",
                    "kill_point": "fst_var_select 前置门暂停边界"})
    assert all(ok for ok, _ in checks.values()), {k: d for k, (ok, d) in checks.items() if not ok}
