# -*- coding: utf-8 -*-
# tools/common/paths.py — run 级资源路径唯一事实源(AGENTS.md「产物落库协议」)
# 全部返回项目根相对路径:工具侧 cwd 相对直接使用,server 侧以 ROOT 前缀拼接
# 顶层 data/ 仅存源输入文件(default_config 默认源/合成数据),run 生成 csv 一律落 runs/{run_id}/data/
from pathlib import Path

RUNS_DIR = "runs"  # run 级聚合根目录:runs/{run_id}/ 内含该 run 全部资源

#============== run 内目录 ===============

def run_dir(run_id):
    return Path(RUNS_DIR) / run_id


def artifact_dir(run_id):
    return run_dir(run_id) / "artifacts"


def error_dir(run_id):
    return run_dir(run_id) / "errors"


def data_dir(run_id):
    return run_dir(run_id) / "data"


def models_dir(run_id):
    return run_dir(run_id) / "models"


def reports_dir(run_id):
    return run_dir(run_id) / "reports"


def session_dir(run_id):
    return run_dir(run_id) / "session"


def run_config_path(run_id):
    return run_dir(run_id) / "config.json"

#============== run 内文件 ===============

def artifact_path(run_id, name):
    return artifact_dir(run_id) / name


def error_path(run_id, name):
    return error_dir(run_id) / name


def data_path(run_id, name):
    return data_dir(run_id) / name


def model_path(run_id):
    return models_dir(run_id) / f"{run_id}_model.txt"


def report_path(run_id):
    return reports_dir(run_id) / f"{run_id}_final_report.xlsx"


def run_meta_path(run_id):
    # UI 元数据(显示别名),server 管理;不入 WORKFLOW、不作工具数据输入
    return session_dir(run_id) / "run_meta.json"
