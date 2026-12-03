# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "data_join"
TOOL = "tools/data_join.py"


def join(cfg, run_id):
    """按 config 关联键连接 data_X 与 data_Y,产出 data/{run_id}_joined.csv。
    输入为拼表前清洗(pre_join_clean)产出的清洗 csv 文件。
    含数据体检:行数、匹配率、target 分布、各 split 样本量、各月样本量、坏率。
    关联键缺失/重复匹配 → invalid_data(退出码 4);
    匹配率<100% → 展示总行数、未匹配行数、匹配率,转交用户判断是否继续(决策点)。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("data_join 宽表连接待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, join,
             param_keys=["data.join_keys", "data.target_col", "data.split_col", "data.month_col"])