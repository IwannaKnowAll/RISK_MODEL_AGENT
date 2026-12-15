# -*- coding: utf-8 -*-
# tools/data_clean.py — 拼表前清洗(pre_join_clean),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 列名映射 → 仅指标列按 clean_rules 特殊值转 nan → ds 格式化 → 月份派生(可选)
# 成功产 artifact {run_id}_pre_join_clean.json + data/{run_id}_X_Cleaned<file_key>.csv 与 data/{run_id}_Y_Cleaned.csv;
# 失败信封落 errors/(AGENTS.md「产物落库协议」5.3)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.io_utils import load_table

TOOL = "tools/data_clean.py"


def _parse_dates(series, col):
    """日期解析:先转字符串再 mixed 解析,兼容 2024-10-31 与整型 20241031(直吃整型会按 epoch 纳秒误析)。
    原值非空但解析失败 → InvalidDataError(退出码 4),含列名与违规示例"""
    parsed = pd.to_datetime(series.astype("string"), format="mixed", errors="coerce")
    bad = series.notna() & parsed.isna()
    if bad.any():
        examples = series[bad].drop_duplicates().head(5).tolist()
        raise InvalidDataError(f"日期列 {col} 存在无法解析的值,示例: {examples}",
                               "修正该列日期格式(支持 2024-10-31 或 20241031)后重跑拼表前清洗(pre_join_clean)")
    return parsed


def clean(cfg, run_id):
    """读已确认的列角色信封,逐文件改名/特殊值转 nan/日期格式化/月份派生,落清洗 csv"""
    roles_env = read_latest(run_id, "column_role_infer")
    roles_res = roles_env["results"]
    if not roles_res.get("user_confirmed"):
        raise BusinessError("列角色未确认,禁止清洗", "先确认列角色推断(column_role_infer)角色卡后重跑拼表前清洗(pre_join_clean)")
    d = cfg["data"]
    mapping = d.get("column_mapping") or {}
    rules = d.get("clean_rules") or []
    ds_cols = d.get("ds_cols") or []
    roles = roles_res["column_roles"]
    files = [(Path(x).stem, x, "X") for x in d["data_x"]] + [(Path(d["data_y"]).stem, d["data_y"], "Y")]
    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)
    file_summary = {}
    for fk, path, kind in files:
        df = load_table(path)
        details = []  # 处理明细 [{action,col,rule,n_rows}],口径见 AGENT/preprocess_agent.md「拼表前清洗」
        fk_map = mapping.get(fk, {})
        for old, new in fk_map.items():
            if old in df.columns:
                details.append({"action": "rename", "col": old, "rule": f"{old} → {new}", "n_rows": len(df)})
        df = df.rename(columns=fk_map)
        # 仅指标列(role=feature,以 new_name 匹配改名后列名)执行特殊值转 nan
        feat_cols = [r["new_name"] for r in roles if r["file_key"] == fk and r["role"] == "feature"]
        hits = {}
        for rule in rules:
            n = 0
            for col in feat_cols:
                if col in df.columns and rule["col_pattern"] in col:
                    mask = df[col].isin(rule["values"])
                    hit = int(mask.sum())
                    n += hit
                    if hit:
                        details.append({"action": "special_to_nan", "col": col,
                                        "rule": f"值 {rule['values']} → nan(列名含「{rule['col_pattern']}」)",
                                        "n_rows": hit})
                    df.loc[mask, col] = np.nan
            hits[rule["col_pattern"]] = n
        ds_done = [c for c in ds_cols if c in df.columns]
        for col in ds_done:
            parsed = _parse_dates(df[col], col)
            details.append({"action": "ds_format", "col": col, "rule": "日期 → %Y%m%d",
                            "n_rows": int(parsed.notna().sum())})
            df[col] = parsed.dt.strftime("%Y%m%d")
        month_derived = None
        if kind == "Y" and d.get("month_derive_from"):
            src = d["month_derive_from"]
            if src not in df.columns:
                raise InvalidDataError(f"月份派生源列 {src} 缺失", "检查 config month_derive_from 与 data_Y 列名后重跑拼表前清洗(pre_join_clean)")
            if df[src].isna().any():
                raise InvalidDataError(f"月份派生源列 {src} 存在空值", "补齐日期列空值后重跑拼表前清洗(pre_join_clean)")
            df[d["month_col"]] = _parse_dates(df[src], src).dt.strftime("%Y%m").astype(int)
            month_derived = {"from": src, "n_rows": len(df)}
            details.append({"action": "month_derive", "col": d["month_col"],
                            "rule": f"{src} → %Y%m 整型", "n_rows": len(df)})
        # 单次写入:全部内存处理(改名/转 nan/ds 格式化/month 派生)完成后最终只写一次,禁止先写后派生再写
        out = out_dir / (f"{run_id}_X_Cleaned{fk}.csv" if kind == "X" else f"{run_id}_Y_Cleaned.csv")
        df.to_csv(out, index=False)
        file_summary[fk] = {"kind": kind, "rows": len(df), "out": str(out),
                            "rules_hit": hits, "ds_converted": ds_done, "month_derived": month_derived,
                            "details": details}
    results = {"files": file_summary}
    summary = {"files": len(file_summary),
               "special_to_nan": sum(sum(f["rules_hit"].values()) for f in file_summary.values())}
    return results, summary


if __name__ == "__main__":
    cli_main("pre_join_clean", TOOL, clean,
             param_keys=["data.data_x", "data.data_y", "data.column_mapping",
                         "data.clean_rules", "data.ds_cols", "data.month_derive_from", "data.month_col"])