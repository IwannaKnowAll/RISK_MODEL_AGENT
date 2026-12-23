# -*- coding: utf-8 -*-
# tools/common/io_utils.py — 数据加载、split/月份校验、run_id 管理
# 口径事实源:AGENT/preprocess_agent.md「数据规范」(base_data/test_data、月份 %Y%m)
from datetime import datetime
from pathlib import Path
import time

import pandas as pd

from common import paths
from common.artifact import BusinessError, InvalidDataError

#============== run_id 管理 ===============

def new_run_id():
    """生成 run_id,格式 YYYYMMDD_HHMMSS(产物落库协议 5.4);
    同号 run 级 config 已存在(同秒起 run)则等待下一秒再生成,消除撞号"""
    while True:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        if not paths.run_config_path(run_id).exists():
            return run_id
        time.sleep(0.05)

#============== 数据加载 ===============

def load_table(path):
    """加载 CSV 为 DataFrame;文件缺失 → 业务失败,扩展名不支持 → 数据校验失败"""
    p = Path(path)
    if not p.exists():
        raise BusinessError(message=f"输入文件缺失: {p}", hint="检查 config 中该文件路径后重跑本步")
    if p.suffix.lower() == ".csv":
        return pd.read_csv(p)
    raise InvalidDataError(message=f"不支持的文件类型: {p}(仅支持 CSV)",
                           hint="将输入文件转为 CSV 后重跑本步")


def load_wide_table(run_id):
    """加载建模宽表 runs/{run_id}/data/{run_id}_joined.csv(宽表连接 data_join 产物)"""
    return load_table(paths.data_path(run_id, f"{run_id}_joined.csv"))

#============== 数据校验 ===============

def _bad_examples(series, mask, limit=5):
    """取违规值示例(去重,最多 limit 个),用于错误信息"""
    return series[mask].drop_duplicates().head(limit).tolist()


def validate_split(df, split_col="split"):
    """校验划分列:取值只允许 base_data/test_data 且无缺失,违规抛 InvalidDataError(退出码 4)。
    不强制两类均非空(单月数据为合法边界,划分映射见 todo_list.md)"""
    if split_col not in df.columns:
        raise InvalidDataError(message=f"宽表缺少划分列 {split_col}",
                               hint="先执行宽表连接(data_join)派生 split 列")
    bad = df[split_col].isna() | ~df[split_col].isin(["base_data", "test_data"])
    if bad.any():
        raise InvalidDataError(
            message=f"划分列 {split_col} 存在非法取值(仅允许 base_data/test_data),示例: {_bad_examples(df[split_col], bad)}",
            hint="检查宽表连接(data_join)的 split_col 切分点与 month_col 后重跑",
        )


def validate_month(df, month_col):
    """校验月份列:格式 %Y%m(六位数字,月份 01-12,兼容 int/str 存法)且无缺失,违规抛 InvalidDataError"""
    if month_col not in df.columns:
        raise InvalidDataError(message=f"数据缺少月份列 {month_col}",
                               hint="月份以 data_Y 自带 month_col 列为唯一来源,检查 config 与 data_Y")
    s = df[month_col]
    text = s.astype("string")
    bad = s.isna() | ~text.str.fullmatch(r"\d{6}")
    if not bad.any():
        month_part = text.str[4:6].astype(int)
        bad = (month_part < 1) | (month_part > 12)
    if bad.any():
        raise InvalidDataError(
            message=f"月份列 {month_col} 存在非法值(要求 %Y%m,如 202601),示例: {_bad_examples(s, bad)}",
            hint="检查 data_Y 月份列格式后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)",
        )


def validate_target(df, target_col):
    """校验标签列:取值只允许 0/1(0=好客户,1=坏客户)且无缺失,违规抛 InvalidDataError(退出码 4)"""
    if target_col not in df.columns:
        raise InvalidDataError(message=f"数据缺少标签列 {target_col}",
                               hint="检查 config 的 target_col 与 data_Y 实际列名")
    bad = df[target_col].isna() | ~df[target_col].isin([0, 1])
    if bad.any():
        raise InvalidDataError(
            message=f"标签列 {target_col} 存在非 0/1 取值,示例: {_bad_examples(df[target_col], bad)}",
            hint="清洗标签列(0=好客户,1=坏客户)后重跑本步",
        )