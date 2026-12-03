# -*- coding: utf-8 -*-
# tools/model_save.py — 模型保存(model_save),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 状态:框架 stub,计算逻辑待实现
from common.artifact import cli_main

STEP = "model_save"
TOOL = "tools/model_save.py"


def model_save(cfg, run_id):
    """正式建模评估(model_train_eval)模型对象落盘 models/{run_id}_model.txt,落库信封。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("model_save 模型保存待实现")


if __name__ == "__main__":
    cli_main(STEP, TOOL, model_save)