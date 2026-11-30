# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 读拼表前清洗(pre_join_clean)后的 cache 文件(X 逐文件含 file_key),清洗摘要随本步信封落库
# data_Y 为基表,各 data_X 按 config 列表顺序依次 inner join;逐连接行数/未匹配/匹配率落库,<100% 转用户判断(Agent 层呈现)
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
    """以 data_Y 为基表,各 data_X 按 config 列表顺序依次 inner join,产出 data/{run_id}_joined.parquet。
    含数据体检:行数、逐文件匹配明细、target 分布、各 split 样本量、各月样本量、坏率。
    关联键缺失/重复匹配、跨文件非关联键同名列 → invalid_data(退出码 4);
    逐连接匹配率<100% → 落库行数差与未匹配行数,确认交互由 Agent 层处理(决策点)。
    返回 (results, summary)"""
    d = cfg["data"]
    keys, target = d["join_keys"], d["target_col"]
    month_col, split_point = d["month_col"], d["split_col"]
    dx = d["data_x"]
    xs = [dx] if isinstance(dx, str) else dx
    x_frames = [(Path(p).stem, load_table(_load_cache(run_id, f"x_clean_{Path(p).stem}.parquet")))
                for p in xs]
    y_key = Path(d["data_y"]).stem
    y = load_table(_load_cache(run_id, "y_clean.parquet"))
    clean_summary = json.loads(_load_cache(run_id, "clean_summary.json").read_text(encoding="utf-8"))

    for k, xf in x_frames:
        _validate_keys(xf, keys, f"data_X({k})")
    _validate_keys(y, keys, "data_Y")
    # 跨文件非关联键同名列冲突 → invalid_data(后缀可经 column_mapping 持久化)
    seen = {}
    for k, df in x_frames + [(y_key, y)]:
        for c in df.columns:
            if c in keys:
                continue
            if c in seen and seen[c] != k:
                raise InvalidDataError(message=f"跨文件非关联键同名列: {c}({seen[c]} 与 {k})",
                                       hint="重命名或剔除同名列(后缀并入 column_mapping)后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
            seen[c] = k
    validate_target(y, target)
    validate_month(y, month_col)

    merged, joins = y, []
    for k, xf in x_frames:
        n_before = len(merged)
        merged = merged.merge(xf, on=keys, how="inner", validate="one_to_one")
        n_unmatched = len(xf) - len(merged)
        joins.append({"file_key": k, "n_x": len(xf), "n_unmatched": n_unmatched,
                      "match_rate": round(len(merged) / len(xf), 6) if len(xf) else None,
                      "n_base_before": n_before, "n_base_after": len(merged)})

    # 派生划分:month <= 切分点 → base_data,否则 test_data(inner join 保证月份无缺失)
    month_num = pd.to_numeric(merged[month_col])
    merged["split"] = np.where(month_num <= split_point, "base_data", "test_data")

    out = Path("data") / f"{run_id}_joined.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(out, index=False)

    results = {
        "out": str(out),
        "n_rows": len(merged),
        "n_y": len(y),
        "joins": joins,
        "target_distribution": _counts(merged[target]),
        "split_counts": _counts(merged["split"]),
        "month_counts": _counts(merged[month_col]),
        "bad_rate": round(float(merged[target].mean()), 6),
        "clean_summary": clean_summary,
    }
    summary = {"n_rows": len(merged), "match_rates": {j["file_key"]: j["match_rate"] for j in joins}}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, join,
             param_keys=["data.join_keys", "data.target_col", "data.split_col", "data.month_col"])