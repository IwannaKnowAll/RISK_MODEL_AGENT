# -*- coding: utf-8 -*-
# tools/iv_calc.py — IV衰减率统计(iv_decay_stats),口径见 AGENT/stats_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "iv_decay_stats"
TOOL = "tools/iv_calc.py"


def iv_calc(cfg, run_id):
    """分箱:非空等频 iv_init_bins 箱 → 卡方合并至 iv_max_bins 箱;空值单独 missing 箱参与 IV。
    三口径:iv_total、iv_train_test、iv_oot;iv_decay_rate=(iv_oot−iv_train_test)/iv_train_test,
    iv_train_test≈0 时置 null 并预警。每指标含 bins 明细;kept/reason 由规则初筛(rule_screen)写回。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("iv_calc IV 计算待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, iv_calc)