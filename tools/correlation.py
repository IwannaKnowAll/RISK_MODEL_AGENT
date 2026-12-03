# -*- coding: utf-8 -*-
# tools/correlation.py — 相关性聚簇(correlation_cluster),口径见 AGENT/stats_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "correlation_cluster"
TOOL = "tools/correlation.py"


def correlation(cfg, run_id):
    """初筛存活指标两两皮尔森(成对完整观测);|r|>corr_cluster_r 并查集归簇。
    输出相关矩阵摘要 + 簇列表,不直接剔除,供指标终筛(var_select)决策。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("correlation 相关计算待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, correlation)