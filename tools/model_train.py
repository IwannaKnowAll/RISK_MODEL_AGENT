# -*- coding: utf-8 -*-
# tools/model_train.py — 正式建模评估(model_train_eval),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "model_train_eval"
TOOL = "tools/model_train.py"


def model_train(cfg, run_id):
    """用超参挑选(hyperparam_choose)用户确认的参数在 train+test 训练,保存 models/{run_id}_model.txt。
    评估:train/test/oot 各自 AUC/KS;oot 等频 eval_bins 箱 bad rate 表;
    模型分数口径 PSI(train+test vs oot)。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("model_train 正式建模待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, model_train)