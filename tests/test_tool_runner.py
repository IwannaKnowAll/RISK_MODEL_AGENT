# -*- coding: utf-8 -*-
# tests/test_tool_runner.py — tool_runner 调度层单测:正常通路/协议退出不重试/异常重试耗尽/超时
# 临时脚本随 pytest tmp_path 自动清理,不留残留
import json
from pathlib import Path

from agents.tool_runner import run_tool
from conftest import RUN


def _script(tmp_path, name, body):
    """写临时工具脚本,返回路径"""
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return str(p)


# 计数脚本模板:每次执行 count.txt 加 1,用于断言实际执行次数
_COUNT = (
    "from pathlib import Path\n"
    "c = Path('count.txt')\n"
    "n = int(c.read_text()) if c.exists() else 0\n"
    "c.write_text(str(n + 1))\n"
)


def test_success_status_line(sandbox, cfg):
    """exit 0:解析 stdout 单行 JSON 并附退出码"""
    script = _script(sandbox, "ok.py",
                     "import json\n"
                     "print(json.dumps({'out': 'artifacts/x.json', 'status': 'success', 'summary': {'n': 1}}))\n")
    s = json.loads(run_tool(script, RUN, "data_peek", cfg()))
    assert s["status"] == "success" and s["exit_code"] == 0 and s["summary"] == {"n": 1}


def test_protocol_exit_not_retried(sandbox, cfg):
    """exit 2/3 属协议退出:不重试原样返回,各只执行 1 次"""
    for code, status in ((2, "error"), (3, "tool_missing")):
        (sandbox / "count.txt").unlink(missing_ok=True)
        script = _script(sandbox, f"exit{code}.py", _COUNT +
                         f"print('{{\"out\": \"errors/x.json\", \"status\": \"{status}\", \"summary\": {{}}}}')\n"
                         f"raise SystemExit({code})\n")
        s = json.loads(run_tool(script, RUN, "data_peek", cfg()))
        assert s["exit_code"] == code and s["status"] == status
        assert (sandbox / "count.txt").read_text() == "1"


def test_abnormal_exit_retries_exhausted(sandbox, cfg):
    """恒 exit 1:重试耗尽(max_retries=1 → 共 2 次),落 errors/ 信封 unknown_error,返回 exit_code=2"""
    script = _script(sandbox, "bad.py", _COUNT + "raise SystemExit(1)\n")
    s = json.loads(run_tool(script, RUN, "data_peek", cfg()))
    assert (sandbox / "count.txt").read_text() == "2"
    assert s["status"] == "error" and s["exit_code"] == 2
    env = json.loads(Path(s["out"]).read_text(encoding="utf-8"))
    assert Path(s["out"]).parts[:3] == ("runs", RUN, "errors")
    assert env["error"]["code"] == "unknown_error" and env["error"]["hint"]


def test_timeout_counts_as_abnormal(sandbox, cfg):
    """超时视同异常退出参与重试:max_retries=0 → 1 次即耗尽,落信封返回 exit_code=2"""
    script = _script(sandbox, "slow.py", "import time\ntime.sleep(30)\n")
    s = json.loads(run_tool(script, RUN, "data_peek", cfg(tool_timeout_seconds=1, max_retries=0)))
    assert s["status"] == "error" and s["exit_code"] == 2
    env = json.loads(Path(s["out"]).read_text(encoding="utf-8"))
    assert "超时" in env["error"]["message"] and env["error"]["code"] == "unknown_error"