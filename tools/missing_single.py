# -*- coding: utf-8 -*-
# tools/missing_single.py — 缺失单一值统计(missing_single_stats),口径见 AGENT/stats_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "missing_single_stats"
TOOL = "tools/missing_single.py"


def missing_single(cfg, run_id):
    """缺失率=空值数/总样本数;单一值率=非空中最高频取值占比。
    每指标 {missing_rate, single_value_rate, kept, reason};kept/reason 由规则初筛(rule_screen)写回。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("missing_single 缺失率/单一值率待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, missing_single)