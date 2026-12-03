# -*- coding: utf-8 -*-
# tools/mocks/_helpers.py — MOCK 公共读取:建模宽表、feature→file_name 映射、初筛存活指标、规则保留判定
# 仅供 tools/mocks/ 下统计/筛选 mock 复用,不入 WORKFLOW
import operator
from pathlib import Path

import pandas as pd

from common.artifact import read_latest

_OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def rule_passes(v, op, value):
    """screen_rules 保留条件判定(语义见 AGENT/screen_agent.md):满足 op 则通过"""
    if op == "is in list":
        return v in value
    if op == "is not in list":
        return v not in value
    return _OPS[op](float(v), value)


def load_wide(run_id):
    """读宽表连接(data_join)信封登记的宽表 csv"""
    env = read_latest(run_id, "data_join")
    return pd.read_csv(env["results"]["wide_path"])


def feature_file_map(run_id):
    """读列角色推断(column_role_infer)信封,role=feature 的 {new_name: file_key},保持角色表顺序"""
    env = read_latest(run_id, "column_role_infer")
    return {r["new_name"]: r["file_key"] for r in env["results"]["column_roles"] if r["role"] == "feature"}


def load_stat_wide(run_id):
    """读统计量宽表合并(stat_wide_merge)信封登记的统计宽表 csv"""
    env = read_latest(run_id, "stat_wide_merge")
    return pd.read_csv(env["results"]["wide_path"])


def survivors(run_id):
    """初筛存活指标:统计宽表 kept==True 的 feature 列表(规则初筛写回后可用)"""
    df = load_stat_wide(run_id)
    return df.loc[df["kept"].astype(str) == "True", "feature"].tolist()