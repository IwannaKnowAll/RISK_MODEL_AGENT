# -*- coding: utf-8 -*-
# tools/data_clean.py — 拼表前清洗(pre_join_clean),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 先按 column_mapping 逐文件改名;clean_rules 特殊值转 np.nan 仅对【指标】列(role=feature,读 column_role_infer 产物)
# ds_cols 日期列转 %Y%m%d;data_Y 无 month 列时按 config month_derive_from 从日期列派生 month(%Y%m 整型)
# 成功不产 artifact:清洗结果逐 X 文件写 cache/{run_id}_x_clean_<file_key>.parquet 与 _y_clean.parquet,供宽表连接(data_join)读取;
# 清洗摘要另写 cache/{run_id}_clean_summary.json,随宽表连接(data_join)产物落库;
# 失败信封落 errors/(AGENTS.md「产物落库协议」5.3)
import json
from pathlib import Path

import numpy as np
import pandas as pd

from common.artifact import cli_main, InvalidDataError, read_latest
from common.io_utils import load_table

STEP = "pre_join_clean"
TOOL = "tools/data_clean.py"


def _clean_one(df, clean_rules, ds_cols, feature_cols):
    """对单个 DataFrame 执行清洗:特殊值规则仅作用于指标列,返回清洗统计(不修改月份列)"""
    rule_stats = []
    for rule in clean_rules:
        pattern, values = rule["col_pattern"], rule["values"]
        cols = [c for c in df.columns if pattern in str(c) and c in feature_cols]
        n_replaced = 0
        for c in cols:
            mask = df[c].isin(values)
            n_replaced += int(mask.sum())
            # where 整列替换,整型列自动升浮点容纳 NaN,避免逐格赋值 dtype 冲突
            df[c] = df[c].where(~mask, np.nan)
        rule_stats.append({"col_pattern": pattern, "values": values,
                           "matched_cols": cols, "n_replaced": n_replaced})
    ds_converted = []
    for c in ds_cols:
        if c not in df.columns:  # ds_cols 按数据集指定,本文件不含该列则跳过
            continue
        # 8 位数字日期(整型/浮点整值/数字串,如 20260225)显式按 %Y%m%d 解析;
        # 否则 pd.to_datetime 会把整型当 epoch 纳秒,20260225 静默变 19700101
        vals = df[c].dropna()
        numeric = pd.api.types.is_numeric_dtype(df[c])
        if numeric:
            iv = vals.astype("int64")
            eight_digit = bool((vals == iv).all() and iv.astype(str).str.fullmatch(r"\d{8}").all())
        else:
            eight_digit = bool(vals.astype(str).str.fullmatch(r"\d{8}").all())
        if eight_digit:
            src = df[c].astype("Int64").astype(str) if numeric else df[c].astype(str)
            parsed = pd.to_datetime(src, format="%Y%m%d", errors="coerce")
        else:
            parsed = pd.to_datetime(df[c], errors="coerce")
        bad = df[c].notna() & parsed.isna()
        if bad.any():
            examples = df.loc[bad, c].drop_duplicates().head(5).tolist()
            raise InvalidDataError(
                message=f"日期列 {c} 存在无法解析的值,示例: {examples}",
                hint="检查该列日期格式(需可解析为日期,如 2024-10-31)后重跑拼表前清洗(pre_join_clean)",
            )
        df[c] = parsed.dt.strftime("%Y%m%d")
        ds_converted.append(c)
    return {"n_rows": len(df), "n_columns": len(df.columns),
            "clean_rules": rule_stats, "ds_cols_converted": ds_converted}


def clean(cfg, run_id):
    """对多个 data_X 与 data_Y 执行拼表前清洗:
    1. 按 column_mapping 逐文件改名(规范名 + 冲突后缀)
    2. 仅对【指标】列(role=feature)按 clean_rules(col_pattern 子串匹配 + values 值列表)将特殊值转 np.nan
    3. ds_cols 指定日期列统一转 %Y%m%d(如 2024-10-31 → 20241031)
    4. data_Y 无 month 列时(config month_derive_from 非空),从该日期列派生 month 列(%Y%m 整型,如 202403)。
    成功:清洗后文件写 cache/(X 逐文件含 file_key),返回 (cache 路径列表, summary),不写 artifacts;
    失败:信封落 errors/"""
    d = cfg["data"]
    clean_rules = d.get("clean_rules") or []
    ds_cols = d.get("ds_cols") or []
    mapping = d.get("column_mapping") or {}
    roles = read_latest(run_id, "column_role_infer")["results"]["column_roles"]
    dx = d["data_x"]
    xs = [dx] if isinstance(dx, str) else dx
    files = [(Path(p).stem, p, "x") for p in xs] + [(Path(d["data_y"]).stem, d["data_y"], "y")]
    cache = Path("cache")
    cache.mkdir(parents=True, exist_ok=True)
    outs, summary = [], {}
    for k, path, side in files:
        df = load_table(path)
        df = df.rename(columns=mapping.get(k, {}))
        # 清洗在改名后 df 上进行,feature 列集合按 new_name 匹配
        feature_cols = {r["new_name"] for r in roles if r["file_key"] == k and r["role"] == "feature"}
        summary[k] = _clean_one(df, clean_rules, ds_cols, feature_cols)
        if side == "y" and d.get("month_derive_from"):
            # month 缺省派生:源列已在上一步统一为 %Y%m%d 字符串,此处转 %Y%m 整型
            src = d["month_derive_from"]
            if df[src].isna().any():
                raise InvalidDataError(
                    message=f"日期列 {src} 存在空值,无法派生月份列 month",
                    hint="补齐 data_Y 日期列空值后重跑拼表前清洗(pre_join_clean)")
            df["month"] = pd.to_datetime(df[src], format="%Y%m%d").dt.strftime("%Y%m").astype(int)
            summary[k]["month_derived"] = {"from": src, "n_rows": len(df)}
        name = f"{run_id}_x_clean_{k}.parquet" if side == "x" else f"{run_id}_y_clean.parquet"
        out = cache / name
        df.to_parquet(out, index=False)
        outs.append(str(out))
    # 清洗摘要 sidecar:供宽表连接(data_join)读取并随其信封落库
    (cache / f"{run_id}_clean_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return outs, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, clean,
             param_keys=["data.data_x", "data.data_y", "data.column_mapping",
                         "data.clean_rules", "data.ds_cols", "data.month_derive_from"],
             artifact=False)