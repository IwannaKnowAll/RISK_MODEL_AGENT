# -*- coding: utf-8 -*-
# tools/csv_peek.py — 数据窥探(data_peek),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 仅支持 CSV;--input 收一个或多个路径,批量一次执行:合法文件按 file_key 合并进同一信封,
# 非法文件逐条记 summary.failed(部分成功);整批全失败抛首个错误(退出码语义同单文件);同文件重跑覆盖
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common import paths
from common.artifact import BusinessError, InvalidDataError, cli_main

STEP = "data_peek"
TOOL = "tools/csv_peek.py"


def _human_size(n_bytes):
    """字节数转可读串,单位自适应 B/KB/MB/GB"""
    size = float(n_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024


def _column_width(dtype, sample):
    """单列每行宽度(字节)固定公式:bool=1、数值/日期=itemsize、object/str=8+49+样本平均串长。
    返回单一宽度;object 列按样本非空串长的平均值四舍五入取整"""
    if dtype.kind == "b":
        return 1
    if dtype.kind in ("i", "u", "f", "M"):
        return dtype.itemsize
    lens = sample.dropna().astype(str).str.len()
    avg = int(round(lens.mean())) if len(lens) else 0
    return 8 + 49 + avg


def _peek_one(cfg, p):
    """单文件剖析:列名/dtype/前 peek_rows 行预览/总行数/文件体积/全量内存预估。
    非法抛 BusinessError/InvalidDataError,由批量层决定部分成功或整批失败"""
    if not p.exists():
        raise BusinessError(f"文件不存在: {p}", "检查文件路径后重跑数据窥探(data_peek)")
    if p.suffix.lower() != ".csv":
        raise InvalidDataError(f"不支持的文件类型: {p.suffix}", "数据窥探仅支持 CSV,请先转为 CSV 后重跑")
    peek_rows = cfg.get("peek_rows", 5)
    try:
        df = pd.read_csv(p, nrows=peek_rows)
    except pd.errors.EmptyDataError:
        raise InvalidDataError(f"CSV 文件为空(无表头): {p}", "检查文件内容后重跑数据窥探(data_peek)")
    if df.shape[1] == 0:
        raise InvalidDataError(f"CSV 文件无有效列: {p}", "检查文件内容后重跑数据窥探(data_peek)")

    # 逐列宽度(样本推断),str 列取样本平均串长
    widths = {c: _column_width(df[c].dtype, df[c]) for c in df.columns}
    # 总行数:只读最窄列(usecols)计数
    narrowest = min(df.columns, key=lambda c: widths[c])
    n_rows = len(pd.read_csv(p, usecols=[narrowest]))

    # 全量内存预估:n_rows×(8+Σ列宽),单值平均预估
    mem_bytes = n_rows * (8 + sum(widths.values()))
    file_bytes = p.stat().st_size

    return {
        "path": str(p),
        "columns": list(df.columns),
        "dtypes": {c: str(t) for c, t in df.dtypes.items()},
        "n_rows": n_rows,
        "preview": json.loads(df.to_json(orient="records")),
        "file_size": {"bytes": file_bytes, "human": _human_size(file_bytes)},
        "mem_estimate": {"bytes": mem_bytes, "human": _human_size(mem_bytes)},
    }


def peek(cfg, run_id, input_paths):
    """批量剖析:input_paths 为路径列表。合法文件合并进已有 data_peek 信封(按 file_key 覆盖更新),
    非法文件逐条记 summary.failed(部分成功,信封仍 success);整批全失败抛首个错误。
    返回 (results, summary)"""
    if not input_paths:
        raise BusinessError("input 为空列表:未提供任何待窥探文件", "请提供待窥探文件路径后重跑数据窥探(data_peek)")
    entries, failed, first_err = {}, [], None
    for path in input_paths:
        p = Path(path)
        try:
            entries[p.stem] = _peek_one(cfg, p)
        except (BusinessError, InvalidDataError) as e:
            if first_err is None:
                first_err = e
            failed.append({"path": str(p), "message": e.message, "hint": e.hint})
    if not entries:
        raise first_err
    # 信封合并:读已有成功信封 results,按 file_key(文件名去扩展名)覆盖更新
    env_path = paths.artifact_path(run_id, f"{run_id}_data_peek.json")
    results = {}
    if env_path.exists():
        old = json.loads(env_path.read_text(encoding="utf-8"))
        if old.get("status") == "success":
            results = old.get("results") or {}
    results.update(entries)
    summary = {
        "files": len(results),
        "peeked": list(entries),
        "failed": failed,
        "n_rows": {k: e["n_rows"] for k, e in entries.items()},
        "columns": {k: len(e["columns"]) for k, e in entries.items()},
        "file_size": {k: e["file_size"]["human"] for k, e in entries.items()},
        "mem_estimate": {k: e["mem_estimate"]["human"] for k, e in entries.items()},
    }
    return results, summary


if __name__ == "__main__":
    # 预解析 --input 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--input", required=True, nargs="+")
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    cli_main(STEP, TOOL, lambda cfg, run_id: peek(cfg, run_id, args.input),
             param_keys=["peek_rows"])
