# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 读清洗 csv → 键校验 → X 间顺序累积 inner join(每步键交集) → 预检(可选,同口径) → Y 基表 left join → split 派生 → 体检,
# 产 data/{run_id}_joined.csv;--precheck 一律只预检不落 csv;--force 跳过预检正式连接;失败信封落 errors/
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common import paths
from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.io_utils import load_table, validate_month, validate_target

TOOL = "tools/data_join.py"
FORBIDDEN_KEY_ROLES = {"target", "month", "feature", "exclude"}  # 这些角色列禁止作连接键(口径 L136)


def _sequential_join(x_frames, xk):
    """X 间顺序累积 inner join(口径见 AGENT/preprocess_agent.md「数据规范」6):
    基文件=可用 x 键最多的 X(并列按登记顺序取先),每步连接键=该文件可用键 ∩ 累积键集,
    交集为空 → invalid_data;返回 (wide, details),details 每步含 keys 与累积宽表 shape(wide_rows/wide_cols)"""
    avail = {fk: [k for k in xk if k in df.columns] for fk, df in x_frames.items()}
    order = sorted(x_frames, key=lambda fk: -len(avail[fk]))  # 稳定排序,并列保持 config 登记顺序
    wide, details, cur_keys = None, [], []
    for fk in order:
        df = x_frames[fk]
        if wide is None:
            wide, cur_keys = df, avail[fk]
            details.append({"file_key": fk, "rows": len(df), "unmatched": 0, "match_rate": 1.0, "keys": cur_keys,
                            "wide_rows": len(df), "wide_cols": df.shape[1]})
            continue
        keys = [k for k in avail[fk] if k in cur_keys]
        if not keys:
            raise InvalidDataError(f"{fk} 与累积宽表无公共 x_join_x 键,无法连接",
                                   "回角色卡改标连接键后重跑宽表连接(data_join)")
        before = len(wide)
        wide = wide.merge(df, on=keys, how="inner")
        cur_keys = keys
        details.append({"file_key": fk, "rows": len(df), "unmatched": before - len(wide),
                        "match_rate": len(wide) / before if before else 0.0, "keys": keys,
                        "wide_rows": len(wide), "wide_cols": wide.shape[1]})
    return wide, details


def build_precheck_report(x_frames, y, yfk, xk, yk, wide=None, details=None):
    """预检报告(data_join --precheck 与 role_precheck 共享单源):
    files 文件清单(rows/cols/可用键子集/连接顺序,X 按 details 连接序 1 起、Y 末位,无 details 时 order=None),
    x_join_steps=details 全量含基表,y_match=Y left join 匹配率与最终宽表 shape
    (实际 merge 取 shape 不落地:同名非键列冲突后缀会增列,禁止算术推 shape)"""
    order = {s["file_key"]: i + 1 for i, s in enumerate(details)} if details else {}
    files = [{"file_key": fk, "rows": len(df), "cols": df.shape[1],
              "keys": [k for k in xk if k in df.columns],
              "order": order.get(fk) if details else None} for fk, df in x_frames.items()]
    if y is not None:
        files.append({"file_key": yfk, "rows": len(y), "cols": y.shape[1],
                      "keys": [k for k in yk if k in y.columns],
                      "order": len(details) + 1 if details else None})
    y_match = None
    if wide is not None and y is not None and yk and all(k in wide.columns for k in yk):
        matched = int(pd.MultiIndex.from_frame(y[yk]).isin(pd.MultiIndex.from_frame(wide[yk])).sum())
        merged = y.merge(wide, on=yk, how="left")
        y_match = {"rows": len(y), "matched": matched, "unmatched": len(y) - matched,
                   "match_rate": matched / len(y) if len(y) else 0.0,
                   "wide_rows": len(merged), "wide_cols": merged.shape[1]}
    return {"x_keys": xk, "y_keys": yk, "issues": [], "files": files,
            "x_join_steps": details or [], "y_match": y_match}


def join(cfg, run_id, precheck, force):
    """键校验 → X 间顺序累积连接 → 预检(可选,同口径) → Y 基表 left join → 划分派生 → 体检摘要"""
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
        x_frames[fk] = load_table(paths.data_path(run_id, f"{run_id}_X_Cleaned{fk}.csv"))
    y = load_table(paths.data_path(run_id, f"{run_id}_Y_Cleaned.csv"))
    if not xk and len(x_frames) > 1:
        raise InvalidDataError("多个 data_X 但 x_join_x_keys 为空,无法相互连接",
                               "回角色卡标记 X join X 连接键后重跑宽表连接(data_join)")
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
    # 快速预检:--precheck 一律只预检不进正式连接(不落 csv、不做 Y 正式合并校验),
    # 报告与 role_precheck 共享 build_precheck_report;全匹配/单 X 情形同样返回 precheck_pending
    if precheck and not force:
        report = build_precheck_report(x_frames, y, Path(d["data_y"]).stem, xk, yk, wide=wide, details=details)
        return {"phase": "precheck_pending", **report}, {"files": len(report["files"]), "steps": len(details)}
    # Y 基表 left join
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
                    "match_rate": matched / len(y) if len(y) else 0.0, "keys": yk})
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
    out = paths.data_path(run_id, f"{run_id}_joined.csv")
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