# -*- coding: utf-8 -*-
# tools/csv_peek.py — 数据窥探(data_peek),口径见 AGENT/preprocess_agent.md「步骤详细口径」
import json

from common.artifact import cli_main
from common.io_utils import load_table

STEP = "data_peek"
TOOL = "tools/csv_peek.py"


def peek(cfg, run_id):
    """读取全部输入文件(字典、data_X、data_Y)前 peek_rows 行 + 完整列名。
    返回 (results, summary):results 每文件含 path/columns/preview,summary 为各文件列数"""
    d = cfg["data"]
    n = cfg.get("peek_rows", 5)
    files = {"dict_file": d["dict_file"], "data_x": d["data_x"], "data_y": d["data_y"]}
    results, summary = {}, {}
    for name, path in files.items():
        df = load_table(path)
        head = df.head(n)
        # to_json 统一处理 NaN→null、numpy 标量与日期序列化,保证信封合法 JSON
        results[name] = {
            "path": str(path),
            "columns": df.columns.tolist(),
            "preview": json.loads(head.to_json(orient="records", date_format="iso")),
        }
        summary[f"{name}_n_columns"] = len(df.columns)
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, peek,
             param_keys=["peek_rows", "data.dict_file", "data.data_x", "data.data_y"])