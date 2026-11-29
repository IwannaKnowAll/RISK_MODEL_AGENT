# -*- coding: utf-8 -*-
# tools/csv_peek.py — 数据窥探(data_peek),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 单文件剖析:CSV 只读前 peek_rows 行(nrows 限内存)+最窄列计行数;Parquet 走 metadata 零全量读取
# 文件体积直接取磁盘 stat;全量内存按固定公式预估,object 列给样本串长区间
# 信封合并:多次调用按 file_key 合并 results 进同一 {run_id}_data_peek.json
# 调用接口:--input 路径直传,一次一文件,路径匹配 config 三输入得 file_key;失败信封落 errors/
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from common.artifact import cli_main, BusinessError, InvalidDataError

STEP = "data_peek"
TOOL = "tools/csv_peek.py"

# 固定公式系数:object 指针 8 字节、str 对象头 49 字节、索引 8 字节/行
_PTR = 8
_STR_HEADER = 49
_INDEX = 8


def _human_bytes(n):
    """字节数转人类可读单位,>=1KB 用 KB,MB/GB 同理"""
    for unit, div in [("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)]:
        if n >= div:
            return f"{n / div:.2f}{unit}"
    return f"{n}B"


def _width(dtype, lengths):
    """单列单值宽度(字节)区间:bool=1,数值/日期=itemsize,object/str=8+49+样本串长(min~max)"""
    if pd.api.types.is_bool_dtype(dtype):
        return (1, 1)
    if pd.api.types.is_numeric_dtype(dtype) or pd.api.types.is_datetime64_any_dtype(dtype):
        w = int(dtype.itemsize)
        return (w, w)
    lo, hi = (min(lengths), max(lengths)) if lengths else (0, 0)
    return (_PTR + _STR_HEADER + lo, _PTR + _STR_HEADER + hi)


def _col_lengths(series):
    """object/str 列样本非空串长列表,其余列返回空"""
    if pd.api.types.is_object_dtype(series.dtype) or pd.api.types.is_string_dtype(series.dtype):
        return series.dropna().astype(str).str.len().tolist()
    return []


def _profile_csv(path, n):
    """CSV:nrows 取前 n 行推断 dtype,只读最窄列(usecols)计总行数"""
    head = pd.read_csv(path, nrows=n)
    columns = head.columns.tolist()
    if not columns:
        raise InvalidDataError(message=f"CSV 无列名: {path}", hint="检查文件是否为空或格式损坏")
    widths = {c: _width(head[c].dtype, _col_lengths(head[c])) for c in columns}
    if len(head) == 0:
        n_rows, method = 0, "nrows_empty"
    else:
        cheapest = min(columns, key=lambda c: widths[c][1])
        n_rows = len(pd.read_csv(path, usecols=[cheapest]))
        method = f"usecols:{cheapest}"
    dtypes = {c: str(head[c].dtype) for c in columns}
    preview = json.loads(head.to_json(orient="records", date_format="iso"))
    return columns, dtypes, widths, n_rows, method, preview


def _profile_parquet(path, n):
    """Parquet:metadata 取行数与 schema(零全量读取),iter_batches 取前 n 行 preview"""
    pf = pq.ParquetFile(path)
    n_rows = pf.metadata.num_rows
    batch = next(pf.iter_batches(batch_size=n), None)
    head = batch.to_pandas() if batch is not None else pf.schema_arrow.empty_table().to_pandas()
    columns = head.columns.tolist()
    widths = {c: _width(head[c].dtype, _col_lengths(head[c])) for c in columns}
    dtypes = {c: str(head[c].dtype) for c in columns}
    preview = json.loads(head.to_json(orient="records", date_format="iso"))
    return columns, dtypes, widths, n_rows, "metadata", preview


def _profile(path, n):
    """单文件剖析:列名/dtype、行数、体积(stat)、全量内存区间(固定公式)"""
    p = Path(path)
    if not p.exists():
        raise BusinessError(message=f"输入文件缺失: {p}", hint="检查传入路径后重跑数据窥探(data_peek)")
    suffix = p.suffix.lower()
    if suffix == ".csv":
        columns, dtypes, widths, n_rows, method, preview = _profile_csv(p, n)
    elif suffix == ".parquet":
        columns, dtypes, widths, n_rows, method, preview = _profile_parquet(p, n)
    else:
        raise InvalidDataError(message=f"不支持的文件类型: {p}(仅支持 CSV/Parquet)",
                               hint="将输入文件转为 CSV 或 Parquet 后重跑数据窥探(data_peek)")
    lo = n_rows * (_INDEX + sum(w[0] for w in widths.values()))
    hi = n_rows * (_INDEX + sum(w[1] for w in widths.values()))
    size = p.stat().st_size
    return {
        "path": str(p),
        "file_name": p.name,
        "n_rows": int(n_rows),
        "n_columns": len(columns),
        "file_size_bytes": size,
        "file_size_human": _human_bytes(size),
        "columns": [{"name": c, "dtype": dtypes[c]} for c in columns],
        "preview": preview,
        "row_count_method": method,
        "est_full_memory_bytes": [int(lo), int(hi)],
        "est_full_memory_human": f"{_human_bytes(lo)}~{_human_bytes(hi)}",
    }


def peek(cfg, run_id, path):
    """单文件入口:--input 路径匹配 config 三输入得 file_key,剖析后按 file_key 合并进同一信封。
    路径不在 config 三输入内 → BusinessError(退出码 2);同文件重跑覆盖更新该 key。
    返回 (results, summary)"""
    d = cfg["data"]
    n = cfg.get("peek_rows", 5)
    files = {"dict_file": d["dict_file"], "data_x": d["data_x"], "data_y": d["data_y"]}
    target = Path(path).resolve()
    matched = [k for k, v in files.items() if Path(v).resolve() == target]
    if not matched:
        raise BusinessError(
            message=f"输入路径不在 config 三输入内: {path}",
            hint="核对 --input 与 config 的 data.dict_file/data_x/data_y 一致后重跑数据窥探(data_peek)")
    file_key = matched[0]
    r = _profile(path, n)
    # 合并语义:读已有 success 信封的 results,本次 file_key 覆盖更新
    env_path = Path("artifacts") / f"{run_id}_{STEP}.json"
    results = {}
    if env_path.exists():
        prev = json.loads(env_path.read_text(encoding="utf-8"))
        if prev.get("status") == "success":
            results = prev.get("results", {})
    results[file_key] = r
    summary = {"files_done": sorted(results), "n_rows": r["n_rows"], "n_columns": r["n_columns"]}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, peek, param_keys=["peek_rows"], input_arg=True, fail_dir="errors")