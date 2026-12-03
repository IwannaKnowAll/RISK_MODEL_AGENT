# -*- coding: utf-8 -*-
# tools/csv_peek.py — 数据窥探(data_peek),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 仅支持 CSV;--input 直传一次一文件,按 file_key 合并进同一信封,同文件重跑覆盖
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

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
    """单列每行宽度(字节)固定公式:bool=1、数值/日期=itemsize、object/str=8+49+样本串长。
    返回 (最小宽度, 最大宽度);object 列按样本非空串长的最小~最大给区间"""
    if dtype.kind == "b":
        return 1, 1
    if dtype.kind in ("i", "u", "f", "M"):
        w = dtype.itemsize
        return w, w
    lens = sample.dropna().astype(str).str.len()
    lo = int(lens.min()) if len(lens) else 0
    hi = int(lens.max()) if len(lens) else 0
    return 8 + 49 + lo, 8 + 49 + hi


def peek(cfg, run_id, input_path):
    """单文件剖析:列名/dtype/前 peek_rows 行预览/总行数/文件体积/全量内存预估,
    合并进已有 data_peek 信封。返回 (results, summary)"""
    p = Path(input_path)
    if not p.exists():
        raise BusinessError(f"文件不存在: {input_path}", "检查文件路径后重跑数据窥探(data_peek)")
    if p.suffix.lower() != ".csv":
        raise InvalidDataError(f"不支持的文件类型: {p.suffix}", "数据窥探仅支持 CSV,请先转为 CSV 后重跑")
    peek_rows = cfg.get("peek_rows", 5)
    try:
        df = pd.read_csv(p, nrows=peek_rows)
    except pd.errors.EmptyDataError:
        raise InvalidDataError(f"CSV 文件为空(无表头): {p}", "检查文件内容后重跑数据窥探(data_peek)")
    if df.shape[1] == 0:
        raise InvalidDataError(f"CSV 文件无有效列: {p}", "检查文件内容后重跑数据窥探(data_peek)")

    # 逐列宽度(样本推断),object 列为区间
    widths = {c: _column_width(df[c].dtype, df[c]) for c in df.columns}
    # 总行数:只读最窄列(usecols)计数,按最小宽度选列
    narrowest = min(df.columns, key=lambda c: widths[c][0])
    n_rows = len(pd.read_csv(p, usecols=[narrowest]))

    # 全量内存预估:n_rows×(8+Σ列宽),object 列取区间两端
    mem_min = n_rows * (8 + sum(w[0] for w in widths.values()))
    mem_max = n_rows * (8 + sum(w[1] for w in widths.values()))
    file_bytes = p.stat().st_size

    entry = {
        "path": str(p),
        "columns": list(df.columns),
        "dtypes": {c: str(t) for c, t in df.dtypes.items()},
        "n_rows": n_rows,
        "preview": json.loads(df.to_json(orient="records")),
        "file_size": {"bytes": file_bytes, "human": _human_size(file_bytes)},
        "mem_estimate": {
            "bytes_min": mem_min, "bytes_max": mem_max,
            "human_min": _human_size(mem_min), "human_max": _human_size(mem_max),
        },
    }
    # 信封合并:读已有成功信封 results,按 file_key(文件名去扩展名)覆盖更新
    env_path = Path("artifacts") / f"{run_id}_data_peek.json"
    results = {}
    if env_path.exists():
        old = json.loads(env_path.read_text(encoding="utf-8"))
        if old.get("status") == "success":
            results = old.get("results") or {}
    results[p.stem] = entry
    summary = {"files": len(results), "file_key": p.stem, "n_rows": n_rows,
               "columns": len(entry["columns"]), "file_size": entry["file_size"]["human"],
               "mem_estimate": f'{entry["mem_estimate"]["human_min"]} ~ {entry["mem_estimate"]["human_max"]}'}
    return results, summary


if __name__ == "__main__":
    # 预解析 --input 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--input", required=True)
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    cli_main(STEP, TOOL, lambda cfg, run_id: peek(cfg, run_id, args.input),
             param_keys=["peek_rows"])
