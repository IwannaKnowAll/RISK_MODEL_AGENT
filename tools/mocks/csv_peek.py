# -*- coding: utf-8 -*-
# tools/mocks/csv_peek.py — MOCK:数据窥探(data_peek),批量部分成功语义与真实实现一致:
# 合法文件按 file_key 合并进同一信封,非法逐条记 summary.failed,整批全失败抛首个错误,同文件重跑覆盖
# 口径见 AGENT/preprocess_agent.md「步骤详细口径」;真实实现为 tools/csv_peek.py
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common import paths
from common.artifact import BusinessError, InvalidDataError, cli_main

TOOL = "tools/mocks/csv_peek.py"


def _peek_one(cfg, p):
    """MOCK 单文件剖析:列名/dtype/前 peek_rows 行预览/总行数"""
    if not p.exists():
        raise BusinessError(f"文件不存在: {p}", "检查文件路径后重跑数据窥探(data_peek)")
    if p.suffix.lower() != ".csv":
        raise InvalidDataError(f"不支持的文件类型: {p.suffix}", "数据窥探仅支持 CSV")
    peek_rows = cfg.get("peek_rows", 5)
    df = pd.read_csv(p, nrows=peek_rows)
    n_rows = len(pd.read_csv(p, usecols=[df.columns[0]]))
    return {"path": str(p), "columns": list(df.columns),
            "dtypes": {c: str(t) for c, t in df.dtypes.items()},
            "n_rows": n_rows,
            "preview": json.loads(df.to_json(orient="records"))}


def peek(cfg, run_id, input_paths):
    """MOCK 批量剖析:语义与 tools/csv_peek.py peek 一致,返回 (results, summary)"""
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
    # 信封合并:读已有成功信封 results,按 file_key 覆盖更新
    env_path = paths.artifact_path(run_id, f"{run_id}_data_peek.json")
    results = {}
    if env_path.exists():
        old = json.loads(env_path.read_text(encoding="utf-8"))
        if old.get("status") == "success":
            results = old.get("results") or {}
    results.update(entries)
    summary = {"files": len(results), "peeked": list(entries), "failed": failed,
               "n_rows": {k: e["n_rows"] for k, e in entries.items()},
               "columns": {k: len(e["columns"]) for k, e in entries.items()}}
    return results, summary


if __name__ == "__main__":
    # 预解析 --input 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--input", required=True, nargs="+")
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    cli_main("data_peek", TOOL, lambda cfg, run_id: peek(cfg, run_id, args.input),
             param_keys=["peek_rows"])
