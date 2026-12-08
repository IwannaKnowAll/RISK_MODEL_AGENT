# -*- coding: utf-8 -*-
# tools/role_precheck.py — 拼表前预检(列角色推断确认卡临时查询,不入 WORKFLOW、不落库、不产 csv)
# 按用户编辑后的角色行解析 xk/yk,仅读原始登记文件的键列(usecols,未涉及指标不读),
# 键校验与 X 间顺序累积 inner join / Y 匹配率复用 tools/data_join.py 同口径
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tools/ 入 path,供 common/data_join 导入

import pandas as pd

from common.artifact import InvalidDataError
from data_join import FORBIDDEN_KEY_ROLES, _sequential_join


def derive_join_keys(rows):
    """由角色行 join_key 标记解析 x_join_x/y_join_x 键列表(去重保行序)"""
    xk, yk = [], []
    for r in rows:
        if "x_join_x" in r["join_key"] and r["new_name"] not in xk:
            xk.append(r["new_name"])
        if "y_join_x" in r["join_key"] and r["new_name"] not in yk:
            yk.append(r["new_name"])
    return xk, yk


def derive_column_mapping(rows):
    """由角色行解析嵌套列名映射 {file_key:{原始列:新列}}(仅 new_name≠原始列名行)。
    与 tools/data_clean.py 读取格式同源:确认写回与预检展示共用,禁止另写扁平格式"""
    mapping = {}
    for r in rows:
        if r["new_name"] != r["column"]:
            mapping.setdefault(r["file_key"], {})[r["column"]] = r["new_name"]
    return mapping


def precheck(cfg, rows):
    """预检主流程:键解析 → 角色/存在/重复校验 → 仅读键列 → X 间连接匹配率 → Y 匹配率。
    校验有问题即返回 issues 不做连接计算;全部通过才计算匹配率。返回 dict 供确认卡展示"""
    d = cfg["data"]
    xk, yk = derive_join_keys(rows)
    issues = []

    def add(message, hint):
        issues.append({"message": message, "hint": hint})

    def result(steps=None, y_match=None):
        return {"x_keys": xk, "y_keys": yk, "issues": issues,
                "x_join_steps": steps or [], "y_match": y_match}

    if not yk:
        add("未标记 y_join_x 键", "在角色卡标记 Y 对 X 连接键后重新预检")
    keyset = set(xk) | set(yk)
    for r in rows:
        if r["new_name"] in keyset and r["role"] in FORBIDDEN_KEY_ROLES:
            add(f"连接键 {r['new_name']} 为 {r['role']} 角色列,禁止作连接键",
                "回角色卡改标连接键后重新预检")
    # data_y 行禁 x_join_x:标签表为左表基准,不参与 X 间连接
    yfk = Path(d["data_y"]).stem if d.get("data_y") else None
    for r in rows:
        if yfk and r["file_key"] == yfk and "x_join_x" in r["join_key"]:
            add(f"data_y 行 {r['column']} 标记 x_join_x:标签表不参与 X 间连接键",
                "回角色卡将该行连接键改为 y_join_x 或 not_key 后重新预检")
    if not d.get("data_x") or not d.get("data_y"):
        add("data_x/data_y 未登记", "先完成列角色推断(column_role_infer)输入登记")
        return result()

    # 文件登记:file_key=文件名去扩展名(与 csv_peek/data_join 同口径)
    files = [(Path(p).stem, Path(p), False) for p in d["data_x"]]
    files.append((Path(d["data_y"]).stem, Path(d["data_y"]), True))
    frames = {}
    for fk, p, is_y in files:
        pairs = [(r["column"], r["new_name"]) for r in rows
                 if r["file_key"] == fk and r["new_name"] in keyset]
        if not p.exists():
            add(f"输入文件缺失: {p}", "检查 config 中该文件路径后重新预检")
            continue
        if not is_y and xk and not any(n in xk for _, n in pairs):
            add(f"{fk} 无任何可用 x_join_x 键,无法接入", "回角色卡为该文件标记连接键后重新预检")
        if not pairs:
            continue
        try:
            df = pd.read_csv(p, usecols=[c for c, _ in pairs])
        except ValueError as e:
            add(f"{fk} 键列读取失败: {e}", "核对角色卡列名与文件实际表头后重新预检")
            continue
        df = df.rename(columns=dict(pairs))
        if df.columns.duplicated().any():
            dup = df.columns[df.columns.duplicated()].tolist()
            add(f"{fk} 重命名后新列名重复: {dup}", "回角色卡为冲突列改不同新列名后重新预检")
            continue
        frames[fk] = (df, is_y)

    x_frames = {fk: df for fk, (df, is_y) in frames.items() if not is_y}
    y_frames = [df for fk, (df, is_y) in frames.items() if is_y]
    y = y_frames[0] if y_frames else None
    if not xk and len(x_frames) > 1:
        add("多个 data_X 但未标记 x_join_x 键,无法相互连接", "回角色卡标记 X join X 连接键后重新预检")
    if xk:
        for fk, df in x_frames.items():
            avail = [k for k in xk if k in df.columns]
            if avail and df.duplicated(subset=avail).any():
                add(f"{fk} 的可用 x_join_x 键 {avail} 存在重复匹配", "回角色卡改标连接键后重新预检")
    if y is None:
        if yk:
            add("data_Y 无任何 y_join_x 键列", "回角色卡为 data_Y 标记 y_join_x 连接键后重新预检")
    else:
        miss = [k for k in yk if k not in y.columns]
        if miss:
            add(f"y_join_x 键 {miss} 在 data_Y 缺失", "回角色卡改标连接键后重新预检")
        elif yk and y.duplicated(subset=yk).any():
            add(f"data_Y 的 y_join_x 键 {yk} 存在重复匹配", "回角色卡改标连接键后重新预检")
    for k in yk:
        if not any(k in df.columns for df in x_frames.values()):
            add(f"y_join_x 键 {k} 在全部 data_X 缺失", "回角色卡改标连接键后重新预检")
    if issues or y is None or not x_frames:
        return result()

    # X 间顺序累积 inner join(每步键交集),与正式连接同口径
    try:
        wide, details = _sequential_join(x_frames, xk)
    except InvalidDataError as e:
        add(e.message, e.hint)
        return result()
    steps = [{"file_key": s["file_key"], "keys": s["keys"], "rows": s["rows"],
              "unmatched": s["unmatched"], "match_rate": s["match_rate"]} for s in details[1:]]
    # Y 基表匹配率(left join 口径,不实际落宽表)
    y_match = None
    if all(k in wide.columns for k in yk):
        matched = int(pd.MultiIndex.from_frame(y[yk]).isin(pd.MultiIndex.from_frame(wide[yk])).sum())
        y_match = {"rows": len(y), "matched": matched, "unmatched": len(y) - matched,
                   "match_rate": matched / len(y) if len(y) else 0.0}
    return result(steps, y_match)