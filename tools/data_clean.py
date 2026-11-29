# -*- coding: utf-8 -*-
# tools/data_clean.py — 拼表前清洗(pre_join_clean),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
# 两项职能:clean_rules 特殊值转 np.nan(列名子串匹配,规则可扩展)、date_cols 日期列转 %Y%m%d
# 月份不派生:month_col 以 data_Y 自带列为唯一来源
# 成功不产 artifact:清洗结果写 cache/{run_id}_x_clean.parquet 与 _y_clean.parquet,供宽表连接(data_join)读取;
# 失败信封落 errors/(AGENTS.md「产物落库协议」5.3)
from common.artifact import cli_main

STEP = "pre_join_clean"
TOOL = "tools/data_clean.py"


def clean(cfg, run_id):
    """对 data_X 与 data_Y 执行拼表前清洗:
    1. 按 clean_rules(col_pattern 子串匹配列名 + values 值列表)将特殊值转 np.nan
    2. date_cols 指定日期列统一转 %Y%m%d(如 2024-10-31 → 20241031)
    月份不派生,month_col 以 data_Y 自带列为唯一来源。
    成功:清洗后文件写 cache/,返回 (cache 路径列表, summary),不写 artifacts;
    失败:信封落 errors/。待实现"""
    raise NotImplementedError("data_clean 拼表前清洗待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, clean,
             param_keys=["data.data_x", "data.data_y", "data.clean_rules", "data.date_cols"],
             artifact=False)