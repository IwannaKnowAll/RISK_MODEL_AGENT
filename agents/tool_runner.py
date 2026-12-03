# -*- coding: utf-8 -*-
# agents/tool_runner.py — 工具 CLI 调用协议(AGENTS.md「工具调用协议」)
# 协议接线为真实实现:subprocess 调 CLI → 解析 stdout 单行 JSON → 附退出码返回
# 超时与重试为确定性实现:仅异常退出(退出码非0/2/3/4,含超时)重试,上限读 config max_retries
import json
import subprocess
import sys
from pathlib import Path

from tools.common.artifact import write_artifact

ROOT = Path(__file__).resolve().parents[1]  # 仓库根:工具脚本一律按仓库根解析,沙箱 cwd 下亦可调用

#============== CLI 调用 ===============

def run_tool(script, run_id, step, config=None, extra_args=None):
    """执行「python tools/<tool>.py --config config/runs/<run_id>.json --run-id <run_id>」,返回单行 JSON 字符串。
    step:步骤英文名(命名事实源注册表),重试耗尽时落失败信封用。
    extra_args:额外 CLI 参数字符串列表(如 ["--input", 路径]、["--force"]),原样追加到命令尾。
    超时秒数读 config tool_timeout_seconds(默认600);超时视同异常退出参与重试。
    退出码语义:0=成功、2=业务失败、3=工具或依赖缺失、4=数据校验失败(协议 4.4),均不重试原样返回;
    异常退出重试耗尽 → 落 errors/ 信封(error.code=unknown_error),返回 exit_code=2。"""
    config = config or f"config/runs/{run_id}.json"
    cfg = json.loads(Path(config).read_text(encoding="utf-8"))
    if cfg.get("mock_mode"):
        # mock 路由:tools/x.py → tools/mocks/x.py(同名镜像),真实 stub 零改动
        script = str(ROOT / "tools" / "mocks" / Path(script).name)
    elif not Path(script).is_absolute():
        script = str(ROOT / script)
    timeout = cfg.get("tool_timeout_seconds", 600)
    attempts = cfg.get("max_retries", 2) + 1
    cmd = [sys.executable, script, "--config", config, "--run-id", run_id]
    if extra_args:
        cmd += extra_args
    for _ in range(attempts):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            continue  # 超时视同异常退出,重试
        if proc.returncode in (0, 2, 3, 4):
            line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
            status = json.loads(line)
            status["exit_code"] = proc.returncode
            return json.dumps(status, ensure_ascii=False)
        # 异常退出(退出码非0/2/3/4)→ 重试
    out = write_artifact(run_id, step, script,
                         params={"config": config, "extra_args": extra_args},
                         status="error",
                         error={"code": "unknown_error",
                                "message": f"超时/异常重试耗尽(尝试{attempts}次): {script}",
                                "hint": "检查工具脚本与运行环境后重跑本步"},
                         out_dir="errors")
    return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)