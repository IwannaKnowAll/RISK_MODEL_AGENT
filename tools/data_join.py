# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 读清洗 csv → 键校验 → 预检(可选) → X 间 inner join → Y 基表 left join → split 派生 → 体检,
# 产 data/{run_id}_joined.csv;--precheck 只做快速预检;--force 跳过预检正式连接;失败信封落 errors/
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.io_utils import load_table, validate_month, validate_target

TOOL = "tools/data_join.py"
FORBIDDEN_KEY_ROLES = {"target", "month", "feature", "exclude"}  # 这些角色列禁止作连接键(口径 L136)


def _key_set(df, keys):
    return set(map(tuple, df[keys].itertuples(index=False, name=None)))


def join(cfg, run_id, precheck, force):
    """键校验 → 预检(可选) → 正式连接 → 划分派生 → 体检摘要"""
    read_latest(run_id, "pre_join_clean")
    roles_env = read_latest(run_id, "column_role_infer")
    d = cfg["data"]
    xk = d.get("x_join_x_keys") or []
    yk = d.get("y_join_x_keys") or []
    if not yk:
        raise BusinessError("y_join_x_keys 缺失", "先确认列角色卡连接键标记,写入 config data.y_join_x_keys 后重跑")
    # 键角色校验:target/month/feature/exclude 角色列作键 → 报错含列名与角色
    for k in sorted(set(xk) | set(yk)):
        for r in roles_env["results"].get("column_roles") or []:
            if r["new_name"] == k and r["role"] in FORBIDDEN_KEY_ROLES:
                raise InvalidDataError(f"连接键 {k} 为 {r['role']} 角色列,禁止作连接键",
                                       "回角色卡改标连接键后重跑宽表连接(data_join)")
    if not d.get("data_x"):
        raise BusinessError("data_x 未登记", "先在 config data.data_x 登记指标文件后重跑宽表连接(data_join)")
    x_frames = {}
    for xp in d["data_x"]:
        fk = Path(xp).stem
        x_frames[fk] = load_table(Path("data") / f"{run_id}_X_Cleaned{fk}.csv")
    y = load_table(Path("data") / f"{run_id}_Y_Cleaned.csv")
    if not xk and len(x_frames) > 1:
        raise InvalidDataError("多个 data_X 但 x_join_x_keys 为空,无法相互连接",
                               "回角色卡标记 X join X 连接键后重跑宽表连接(data_join)")
    # 键校验:x 键须存在于全部 data_X,y 键须存在于 Y 与 X 侧;重复匹配 → invalid_data
    for k in xk:
        for fk, df in x_frames.items():
            if k not in df.columns:
                raise InvalidDataError(f"x_join_x 键 {k} 在 {fk} 缺失", "回角色卡改标连接键后重跑宽表连接(data_join)")
    for k in yk:
        if k not in y.columns or any(k not in df.columns for df in x_frames.values()):
            raise InvalidDataError(f"y_join_x 键 {k} 在 Y 或 X 侧缺失", "回角色卡改标连接键后重跑宽表连接(data_join)")
    if xk:
        for fk, df in x_frames.items():
            if df.duplicated(subset=xk).any():
                raise InvalidDataError(f"{fk} 的 x_join_x 键 {xk} 存在重复匹配", "回角色卡改标连接键后重跑宽表连接(data_join)")
    if y.duplicated(subset=yk).any():
        raise InvalidDataError(f"data_Y 的 y_join_x 键 {yk} 存在重复匹配", "回角色卡改标连接键后重跑宽表连接(data_join)")
    # 快速预检:各 data_X 间 x 键两两匹配率;任一 <100% 且未 force → precheck_pending 不进正式连接
    if precheck and not force and xk and len(x_frames) > 1:
        names = list(x_frames)
        pairs = []
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                sa = _key_set(x_frames[names[i]], xk)
                sb = _key_set(x_frames[names[j]], xk)
                rate = len(sa & sb) / min(len(sa), len(sb)) if sa and sb else 0.0
                pairs.append({"left": names[i], "right": names[j], "match_rate": rate})
        if any(p["match_rate"] < 1.0 for p in pairs):
            return {"phase": "precheck_pending", "pairs": pairs}, {"pairs": len(pairs)}
    # 正式连接:X 间 inner join,再 Y 基表 left join
    wide, details = None, []
    for fk, df in x_frames.items():
        if wide is None:
            wide = df
            details.append({"file_key": fk, "rows": len(df), "unmatched": 0, "match_rate": 1.0})
            continue
        before = len(wide)
        wide = wide.merge(df, on=xk, how="inner")
        details.append({"file_key": fk, "rows": len(df), "unmatched": before - len(wide),
                        "match_rate": len(wide) / before if before else 0.0})
    # 合并后校验:y 键须存在于宽表(防同名冲突后缀吞键)且唯一(防 left join 行数爆炸)
    for k in yk:
        if k not in wide.columns:
            raise InvalidDataError(f"y_join_x 键 {k} 在合并后宽表缺失(可能被同名非键列冲突后缀吞并)",
                                   "回角色卡为冲突列标注新列名后缀后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
    if wide.duplicated(subset=yk).any():
        raise InvalidDataError(f"合并后宽表的 y_join_x 键 {yk} 存在重复匹配", "回角色卡改标连接键后重跑宽表连接(data_join)")
    matched = int(pd.MultiIndex.from_frame(y[yk]).isin(pd.MultiIndex.from_frame(wide[yk])).sum())
    wide = y.merge(wide, on=yk, how="left")
    details.append({"file_key": Path(d["data_y"]).stem, "rows": len(y), "unmatched": len(y) - matched,
                    "match_rate": matched / len(y) if len(y) else 0.0})
    # 数据校验与派生划分
    month_col, target = d["month_col"], d["target_col"]
    validate_target(wide, target)
    validate_month(wide, month_col)
    wide["split"] = np.where(wide[month_col] <= d["split_col"], "base_data", "test_data")
    month_counts = {str(k): int(v) for k, v in wide[month_col].value_counts().sort_index().items()}
    bad_by_month = {str(k): float(v) for k, v in wide.groupby(month_col)[target].mean().sort_index().items()}
    reserved = set(xk) | set(yk) | {month_col, target, "split"} | set(d.get("id_cols") or [])
    n_features = sum(c not in reserved for c in wide.columns)
    health = {"n_rows": len(wide),
              "base_data": int((wide["split"] == "base_data").sum()),
              "test_data": int((wide["split"] == "test_data").sum()),
              "month_counts": month_counts, "bad_rate": float(wide[target].mean()),
              "bad_rate_by_month": bad_by_month}
    out = Path("data") / f"{run_id}_joined.csv"
    wide.to_csv(out, index=False)
    results = {"phase": "joined", "wide_path": str(out), "n_rows": len(wide),
               "n_features": n_features, "join_details": details,
               "target_dist": {str(k): int(v) for k, v in wide[target].value_counts().sort_index().items()},
               "health": health}
    summary = {"n_rows": len(wide), "n_features": n_features,
               "base_data": health["base_data"], "test_data": health["test_data"]}
    return results, summary


if __name__ == "__main__":
    # 预解析 --precheck/--force 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--precheck", action="store_true")
    parser.add_argument("--force", action="store_true")
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    cli_main("data_join", TOOL, lambda cfg, run_id: join(cfg, run_id, args.precheck, args.force),
             param_keys=["data.x_join_x_keys", "data.y_join_x_keys", "data.split_col", "data.month_col", "data.target_col"])