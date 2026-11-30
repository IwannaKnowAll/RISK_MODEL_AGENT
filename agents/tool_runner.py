# -*- coding: utf-8 -*-
# agents/tool_runner.py — 工具 CLI 调用协议(AGENTS.md 第 3 节)
# 协议接线为真实实现:subprocess 调 CLI → 解析 stdout 单行 JSON → 附退出码返回
# run 级 config:起 run 时复制 default_config.json 创建 config/runs/{run_id}.json,
# 本 run 全部工具统一读取;确认写回只改 run 级文件,不改 default_config.json
import json
import shutil
import subprocess
import sys
from pathlib import Path

#============== run 级 config ===============

def run_config_path(run_id):
    """run 级 config 路径(相对项目根/cwd)"""
    return f"config/runs/{run_id}.json"


def ensure_run_config(run_id):
    """起 run 时复制 default_config.json 创建 run 级 config;已存在则直接复用"""
    p = Path(run_config_path(run_id))
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile("config/default_config.json", p)
    return str(p)

#============== CLI 调用 ===============

def run_tool(script, run_id, config=None, input_path=None):
    """执行「python tools/<tool>.py --config ... --run-id ...」,返回单行 JSON 字符串。
    config:None 时统一用 run 级 config/runs/{run_id}.json(不存在则创建)。
    input_path:一次一文件步骤(如 data_peek)的 --input 路径,非 None 时追加。
    退出码语义:0=成功、2=业务失败、3=工具或依赖缺失、4=数据校验失败(协议 3.4)"""
    if config is None:
        config = ensure_run_config(run_id)
    cmd = [sys.executable, script, "--config", config, "--run-id", run_id]
    if input_path is not None:
        cmd += ["--input", input_path]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    status = json.loads(line)
    status["exit_code"] = proc.returncode
    return json.dumps(status, ensure_ascii=False)