# -*- coding: utf-8 -*-
# tools/csv_peek.py — 数据窥探(data_peek),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "data_peek"
TOOL = "tools/csv_peek.py"


def peek(cfg, run_id):
    """读取全部输入文件(字典、data_X、data_Y)前 peek_rows 行 + 完整列名。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("csv_peek 数据窥探待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, peek,
             param_keys=["peek_rows", "data.dict_file", "data.data_x", "data.data_y"])