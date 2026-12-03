# -*- coding: utf-8 -*-
# tools/stat_merge.py — 统计量宽表合并(stat_wide_merge)与统计量宽表补齐(stat_wide_complete),同一工具两次调用
# 口径见 AGENT/stats_agent.md「步骤详细口径」;状态:框架 stub,计算逻辑待实现
import argparse
import sys

from common.artifact import cli_main

TOOL = "tools/stat_merge.py"


def stat_merge(cfg, run_id):
    """合并缺失单一值/IV衰减率/PSI 统计为统计量宽表,落 data/{run_id}_stat_wide.csv。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("stat_merge 统计量宽表合并待实现")


def stat_complete(cfg, run_id):
    """簇号/gain 并入统计量宽表,被规则初筛剔除指标填 null。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("stat_merge 统计量宽表补齐待实现")


if __name__ == "__main__":
    # 预解析 --phase 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id,
    # 不剥离会报未知参数错误退出、无状态行(协议 4.3)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--phase", required=True, choices=["merge", "complete"])
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    if args.phase == "merge":
        cli_main("stat_wide_merge", TOOL, stat_merge)
    else:
        cli_main("stat_wide_complete", TOOL, stat_complete)