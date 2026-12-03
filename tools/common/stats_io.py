# -*- coding: utf-8 -*-
# tools/common/stats_io.py — 统计类步骤公共读取:建模宽表、feature→file_name 映射
# 逻辑源自 mocks/_helpers.py,真实工具统一走此模块,不依赖 mocks/
from common.artifact import read_latest
from common.io_utils import load_table


def load_wide(run_id):
    """读宽表连接(data_join)信封登记的宽表 csv"""
    env = read_latest(run_id, "data_join")
    return load_table(env["results"]["wide_path"])


def feature_file_map(run_id):
    """读列角色推断(column_role_infer)信封,role=feature 的 {new_name: file_key},保持角色表顺序"""
    env = read_latest(run_id, "column_role_infer")
    return {r["new_name"]: r["file_key"] for r in env["results"]["column_roles"] if r["role"] == "feature"}