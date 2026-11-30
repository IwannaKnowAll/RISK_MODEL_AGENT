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

from tools.common.artifact import BusinessError, read_latest, write_artifact

#============== 决策点硬门禁(与 AGENTS.md 命名注册表/项目文档 WORKFLOW 对齐) ===============

# WORKFLOW 全序(项目文档§2);决策点 = 注册表标注「用户确认」的步骤
WORKFLOW_STEPS = [
    "data_peek", "column_role_infer", "pre_join_clean", "data_join",
    "missing_single_stats", "iv_decay_stats", "psi_stats", "stat_wide_merge",
    "rule_screen", "correlation_cluster", "pre_model_importance", "stat_wide_complete",
    "var_select", "bayes_search", "hyperparam_choose", "model_train_eval",
    "model_save", "final_report",
]
DECISION_STEPS = ["column_role_infer", "var_select", "hyperparam_choose"]

# 工具脚本 → 步骤英文名(仅经 run_tool 接线的脚本;in-process 步骤不经本门禁)
SCRIPT_STEP = {
    "tools/csv_peek.py": "data_peek",
    "tools/data_clean.py": "pre_join_clean",
    "tools/data_join.py": "data_join",
    "tools/missing_single.py": "missing_single_stats",
    "tools/iv_calc.py": "iv_decay_stats",
    "tools/psi_calc.py": "psi_stats",
    "tools/correlation.py": "correlation_cluster",
    "tools/lgbm_importance.py": "pre_model_importance",
    "tools/var_select.py": "var_select",
    "tools/bayes_search.py": "bayes_search",
    "tools/model_train.py": "model_train_eval",
}

# 成功不产 artifact 的步骤 → 失败信封落 errors/(协议 5.3)
NO_ARTIFACT_STEPS = {"pre_join_clean", "rule_screen"}


def run_list_files(p):
    """通用工具文件清单(list_files)共享入口:所有 Agent 可语义调用(AGENTS.md 2.5),不落库"""
    if not p.get("input"):
        return json.dumps({"status": "error", "error": {
            "code": 2, "message": "list_files 缺少 input 参数",
            "hint": "传 input=目录实际路径;路径未知时向用户询问"}},
            ensure_ascii=False)
    return run_tool("tools/common/list_files.py", p["run_id"], p.get("config"), input_path=p["input"])


def _decision_gate(script, run_id):
    """上游决策点硬门禁:凡 WORKFLOW 位置在决策点之后的步骤,逐一检查其前全部决策点
    信封 results.user_confirmed=true;缺失或未确认 → 结构化拒绝(decision_pending),不执行工具。
    通过返回 None,拒绝返回单行 JSON 状态(与 run_tool 返回同口径)"""
    step = SCRIPT_STEP.get(script)
    if step is None:
        return None
    idx = WORKFLOW_STEPS.index(step)
    pending = []
    for d in DECISION_STEPS:
        if WORKFLOW_STEPS.index(d) >= idx:
            continue
        try:
            ok = read_latest(run_id, d)["results"].get("user_confirmed") is True
        except BusinessError:
            ok = False  # 决策点信封缺失/非 success 同样视为未确认
        if not ok:
            pending.append(d)
    if not pending:
        return None
    err = {"code": "decision_pending",
           "message": f"上游决策点未确认:{pending},拒绝执行 {step}",
           "hint": "先在对应决策点确认卡完成用户确认(信封 user_confirmed=true)后再重跑本步"}
    out = write_artifact(run_id, step, script, {}, "error", error=err,
                         out_dir="errors" if step in NO_ARTIFACT_STEPS else "artifacts")
    return json.dumps({"out": out, "status": "error", "summary": {}, "error": err, "exit_code": 2},
                      ensure_ascii=False)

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

def run_tool(script, run_id, config=None, input_path=None, flags=None):
    """执行「python tools/<tool>.py --config ... --run-id ...」,返回单行 JSON 字符串。
    config:None 时统一用 run 级 config/runs/{run_id}.json(不存在则创建)。
    input_path:一次一文件步骤(如 data_peek)的 --input 路径,非 None 时追加。
    flags:额外 CLI 开关列表(如 ["--precheck"]),非 None 时追加。
    退出码语义:0=成功、2=业务失败、3=工具或依赖缺失、4=数据校验失败(协议 3.4)。
    执行前先过决策点硬门禁:上游决策点未确认 → 直接返回 decision_pending 拒绝,不执行工具"""
    blocked = _decision_gate(script, run_id)
    if blocked is not None:
        return blocked
    if config is None:
        config = ensure_run_config(run_id)
    cmd = [sys.executable, script, "--config", config, "--run-id", run_id]
    if input_path is not None:
        cmd += ["--input", input_path]
    if flags:
        cmd += list(flags)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    status = json.loads(line)
    status["exit_code"] = proc.returncode
    return json.dumps(status, ensure_ascii=False)