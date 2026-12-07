# -*- coding: utf-8 -*-
# tools/mocks/data_join.py — MOCK:宽表连接(data_join)
# 读清洗 csv → X 间顺序累积 inner join(每步键交集) → Y 基表连接 → split 派生 → 数据体检,产 data/{run_id}_joined.csv
# --precheck 只做快速预检;--force 跳过预检正式连接;口径见 AGENT/preprocess_agent.md
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest

TOOL = "tools/mocks/data_join.py"


def _key_set(df, keys):
    return set(map(tuple, df[keys].itertuples(index=False, name=None)))


def _sequential_join(x_frames, xk):
    """MOCK 顺序累积 inner join,与 tools/data_join.py 同口径:
    基文件=可用 x 键最多的 X(并列按登记顺序取先),每步连接键=该文件可用键 ∩ 累积键集,
    交集为空 → invalid_data;返回 (wide, details),details 每步含 keys"""
    avail = {fk: [k for k in xk if k in df.columns] for fk, df in x_frames.items()}
    order = sorted(x_frames, key=lambda fk: -len(avail[fk]))  # 稳定排序,并列保持 config 登记顺序
    wide, details, cur_keys = None, [], []
    for fk in order:
        df = x_frames[fk]
        if wide is None:
            wide, cur_keys = df, avail[fk]
            details.append({"file_key": fk, "rows": len(df), "unmatched": 0, "match_rate": 1.0, "keys": cur_keys})
            continue
        keys = [k for k in avail[fk] if k in cur_keys]
        if not keys:
            raise InvalidDataError(f"{fk} 与累积宽表无公共 x_join_x 键,无法连接",
                                   "回角色卡改标连接键后重跑宽表连接(data_join)")
        before = len(wide)
        wide = wide.merge(df, on=keys, how="inner")
        cur_keys = keys
        details.append({"file_key": fk, "rows": len(df), "unmatched": before - len(wide),
                        "match_rate": len(wide) / before if before else 0.0, "keys": keys})
    return wide, details


def join(cfg, run_id, precheck, force):
    """MOCK 连接:键校验 → X 间顺序累积连接 → 预检(可选,同口径) → Y 基表 left join → 划分派生 → 体检摘要"""
    read_latest(run_id, "pre_join_clean")
    d = cfg["data"]
    xk = d.get("x_join_x_keys") or []
    yk = d.get("y_join_x_keys") or []
    if not yk:
        raise BusinessError("y_join_x_keys 缺失", "先确认列角色卡连接键标记,写入 config data.y_join_x_keys 后重跑")
    x_frames = {}
    for xp in d["data_x"]:
        fk = Path(xp).stem
        x_frames[fk] = pd.read_csv(Path("data") / f"{run_id}_X_Cleaned{fk}.csv")
    y = pd.read_csv(Path("data") / f"{run_id}_Y_Cleaned.csv")
    # 键校验:每个 x 键存在于至少一个 X,每个 X 至少 1 个可用 x 键;y 键存在于 Y(X 侧由合并后校验兜底)
    avail = {fk: [k for k in xk if k in df.columns] for fk, df in x_frames.items()}
    for k in xk:
        if not any(k in a for a in avail.values()):
            raise InvalidDataError(f"x_join_x 键 {k} 在全部 data_X 缺失", "回角色卡改标连接键后重跑宽表连接(data_join)")
    if xk:
        for fk, a in avail.items():
            if not a:
                raise InvalidDataError(f"{fk} 无任何可用 x_join_x 键,无法接入", "回角色卡为该文件改标连接键后重跑宽表连接(data_join)")
        # 重复匹配:各 X 按其可用 x 键子集查重复
        for fk, df in x_frames.items():
            if df.duplicated(subset=avail[fk]).any():
                raise InvalidDataError(f"{fk} 的可用 x_join_x 键 {avail[fk]} 存在重复匹配", "回角色卡改标连接键后重跑宽表连接(data_join)")
    for k in yk:
        if k not in y.columns:
            raise InvalidDataError(f"y_join_x 键 {k} 在 data_Y 缺失", "回角色卡改标连接键后重跑宽表连接(data_join)")
    if y.duplicated(subset=yk).any():
        raise InvalidDataError(f"data_Y 的 y_join_x 键 {yk} 存在重复匹配", "回角色卡改标连接键后重跑宽表连接(data_join)")
    # X 间顺序累积 inner join(每步键交集);预检与正式连接同口径
    wide, details = _sequential_join(x_frames, xk)
    # 快速预检:任一步匹配率 <100% 且未 force → precheck_pending 不进正式连接(不落 csv)
    if precheck and not force and xk and len(x_frames) > 1:
        steps = [{"file_key": s["file_key"], "keys": s["keys"], "match_rate": s["match_rate"]} for s in details[1:]]
        if any(s["match_rate"] < 1.0 for s in steps):
            return {"phase": "precheck_pending", "steps": steps}, {"steps": len(steps)}
    # Y 基表 left join
    x_keys = _key_set(wide, yk)
    matched = int(y[yk].apply(tuple, axis=1).isin(x_keys).sum())
    wide = y.merge(wide, on=yk, how="left")
    details.append({"file_key": Path(d["data_y"]).stem, "rows": len(y), "unmatched": len(y) - matched,
                    "match_rate": matched / len(y) if len(y) else 0.0, "keys": yk})
    # 派生划分与数据体检
    month_col, target = d["month_col"], d["target_col"]
    wide["split"] = np.where(wide[month_col] <= d["split_col"], "base_data", "test_data")
    if not wide[target].isin([0, 1]).all():
        raise InvalidDataError(f"标签列 {target} 取值非 0/1", "检查标签文件取值后重跑宽表连接(data_join)")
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