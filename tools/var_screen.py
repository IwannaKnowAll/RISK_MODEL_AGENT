# -*- coding: utf-8 -*-
# tools/var_screen.py — 规则初筛(rule_screen),口径见 AGENT/screen_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现;成功路径不新增 artifact(kept/reason 写回宽表 csv,瀑布表写入 stat_wide_merge 信封)
from common.artifact import cli_main

STEP = "rule_screen"
TOOL = "tools/var_screen.py"


def rule_screen(cfg, run_id):
    """按 screen_rules 逐规则执行剔除/预警判定,kept/reason 写回宽表 csv,
    筛选瀑布表写入统计量宽表合并(stat_wide_merge)信封 results。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("var_screen 规则初筛待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, rule_screen, param_keys=["screen_rules", "screen_options"])