# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 读拼表前清洗(pre_join_clean)后的 cache 文件,清洗摘要随本步信封落库
import json
from pathlib import Path

import numpy as np
import pandas as pd

from common.artifact import cli_main, BusinessError, InvalidDataError
from common.io_utils import load_table, validate_month, validate_target

STEP = "data_join"
TOOL = "tools/data_join.py"


def _load_cache(run_id, name):
    """读 cache 文件,缺失 → 业务失败,hint 提示先执行拼表前清洗(pre_join_clean)"""
    path = Path("cache") / f"{run_id}_{name}"
    if not path.exists():
        raise BusinessError(message=f"清洗产物缺失: {path}",
                            hint="先执行拼表前清洗(pre_join_clean)后再重跑宽表连接(data_join)")
    return path


def _validate_keys(df, keys, name):
    """关联键校验:列存在、无缺失、无重复(任一侧重复即重复匹配风险)→ invalid_data"""
    missing = [k for k in keys if k not in df.columns]
    if missing:
        raise InvalidDataError(message=f"{name} 缺少关联键列: {missing}",
                               hint="检查 config 的 join_keys 与输入文件实际列名")
    null_mask = df[keys].isna().any(axis=1)
    if null_mask.any():
        raise InvalidDataError(message=f"{name} 关联键存在缺失值,共 {int(null_mask.sum())} 行",
                               hint="补齐或剔除关联键缺失的样本后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
    dup_mask = df.duplicated(subset=keys)
    if dup_mask.any():
        examples = df.loc[dup_mask, keys].drop_duplicates().head(5).to_dict(orient="records")
        raise InvalidDataError(message=f"{name} 关联键存在重复(重复匹配),示例: {examples}",
                               hint="去重或修正关联键后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")


def _counts(series):
    """取值计数,键统一转 str 保证 JSON 合法;缺失计入 null 键"""
    vc = series.value_counts(dropna=False)
    return {("null" if pd.isna(k) else str(k)): int(v) for k, v in vc.items()}


def join(cfg, run_id):
    """按 config 关联键连接 data_X 与 data_Y,产出 data/{run_id}_joined.parquet。
    含数据体检:行数、匹配率、target 分布、各 split 样本量、各月样本量、坏率。
    关联键缺失/重复匹配 → invalid_data(退出码 4);
    匹配率<100% → 落库总行数、未匹配行数、匹配率,确认交互由 Agent 层处理(决策点)。
    返回 (results, summary)"""
    d = cfg["data"]
    keys, target = d["join_keys"], d["target_col"]
    month_col, split_point = d["month_col"], d["split_col"]
    x = load_table(_load_cache(run_id, "x_clean.parquet"))
    y = load_table(_load_cache(run_id, "y_clean.parquet"))
    clean_summary = json.loads(_load_cache(run_id, "clean_summary.json").read_text(encoding="utf-8"))

    _validate_keys(x, keys, "data_X")
    _validate_keys(y, keys, "data_Y")
    overlap = (set(x.columns) & set(y.columns)) - set(keys)
    if overlap:
        raise InvalidDataError(message=f"data_X 与 data_Y 存在非关联键同名列: {sorted(overlap)}",
                               hint="重命名或剔除同名列后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
    validate_target(y, target)
    validate_month(y, month_col)

    merged = x.merge(y, on=keys, how="left", validate="one_to_one", indicator=True)
    n_unmatched = int((merged["_merge"] != "both").sum())
    merged = merged.drop(columns="_merge")
    match_rate = round(1 - n_unmatched / len(x), 6) if len(x) else None

    # 派生划分:month <= 切分点 → base_data,否则 test_data;未匹配行月份缺失,split 置 null
    month_num = pd.to_numeric(merged[month_col])
    split = pd.Series(np.where(month_num <= split_point, "base_data", "test_data"), index=merged.index)
    split[merged[month_col].isna()] = None
    merged["split"] = split

    out = Path("data") / f"{run_id}_joined.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(out, index=False)

    results = {
        "out": str(out),
        "n_rows": len(merged),
        "n_x": len(x),
        "n_y": len(y),
        "n_unmatched": n_unmatched,
        "match_rate": match_rate,
        "target_distribution": _counts(merged[target]),
        "split_counts": _counts(merged["split"]),
        "month_counts": _counts(merged[month_col]),
        "bad_rate": round(float(merged[target].mean()), 6) if n_unmatched < len(merged) else None,
        "clean_summary": clean_summary,
    }
    summary = {"n_rows": len(merged), "n_unmatched": n_unmatched, "match_rate": match_rate}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, join,
             param_keys=["data.join_keys", "data.target_col", "data.split_col", "data.month_col"])