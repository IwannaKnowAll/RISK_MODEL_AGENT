# -*- coding: utf-8 -*-
# tools/mocks/csv_peek.py — MOCK:数据窥探(data_peek),按 file_key 合并进同一信封,同文件重跑覆盖
# 口径见 AGENT/preprocess_agent.md「步骤详细口径」;真实实现为 tools/csv_peek.py
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import BusinessError, InvalidDataError, cli_main

TOOL = "tools/mocks/csv_peek.py"


def peek(cfg, run_id, input_path):
    """MOCK 单文件剖析:列名/dtype/前 peek_rows 行预览/总行数,合并进已有 data_peek 信封"""
    p = Path(input_path)
    if not p.exists():
        raise BusinessError(f"文件不存在: {input_path}", "检查文件路径后重跑数据窥探(data_peek)")
    if p.suffix.lower() not in (".csv", ".parquet"):
        raise InvalidDataError(f"不支持的文件类型: {p.suffix}", "数据窥探仅支持 CSV/Parquet")
    peek_rows = cfg.get("peek_rows", 5)
    if p.suffix.lower() == ".csv":
        df = pd.read_csv(p, nrows=peek_rows)
        n_rows = len(pd.read_csv(p, usecols=[df.columns[0]]))
    else:
        full = pd.read_parquet(p)
        n_rows = len(full)
        df = full.head(peek_rows)
    entry = {"path": str(p), "columns": list(df.columns),
             "dtypes": {c: str(t) for c, t in df.dtypes.items()},
             "n_rows": n_rows,
             "preview": json.loads(df.to_json(orient="records"))}
    # 信封合并:读已有成功信封 results,按 file_key 覆盖更新
    env_path = Path("artifacts") / f"{run_id}_data_peek.json"
    results = {}
    if env_path.exists():
        old = json.loads(env_path.read_text(encoding="utf-8"))
        if old.get("status") == "success":
            results = old.get("results") or {}
    results[p.stem] = entry
    summary = {"files": len(results), "file_key": p.stem, "n_rows": n_rows, "columns": len(entry["columns"])}
    return results, summary


if __name__ == "__main__":
    # 预解析 --input 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--input", required=True)
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    cli_main("data_peek", TOOL, lambda cfg, run_id: peek(cfg, run_id, args.input),
             param_keys=["peek_rows"])