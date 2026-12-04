# -*- coding: utf-8 -*-
# tools/model_save.py — 模型登记保存校验(model_save),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 裁决(2026-12-04,A 案):模型文件由正式建模评估(model_train_eval)训练后落盘,本步只做登记保存校验:
# 读上游信封 model_path,校验文件存在 + lgb.Booster 可加载 + 特征名与指标终筛(final_var_select)selected 一致
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import lightgbm as lgb

from common.artifact import BusinessError, cli_main, read_latest

STEP = "model_save"
TOOL = "tools/model_save.py"


def model_save(cfg, run_id):
    """校验正式建模评估(model_train_eval)落盘的模型文件并登记 model_path。
    返回 (results, summary)"""
    env = read_latest(run_id, "model_train_eval")
    model_path = env["results"].get("model_path")
    if not model_path:
        raise BusinessError("上游正式建模评估(model_train_eval)信封缺少 model_path",
                            "重跑正式建模评估(model_train_eval,tools/model_train.py)后再重跑本步")
    path = Path(model_path)
    if not path.exists():
        raise BusinessError(f"模型文件不存在: {model_path}",
                            "重跑正式建模评估(model_train_eval,tools/model_train.py)重新生成模型文件后再重跑本步")
    try:
        booster = lgb.Booster(model_file=str(path))
    except lgb.basic.LightGBMError as e:
        raise BusinessError(f"模型文件无法加载: {model_path},{e}",
                            "重跑正式建模评估(model_train_eval,tools/model_train.py)重新生成模型文件后再重跑本步")
    selected = read_latest(run_id, "final_var_select")["results"]["selected"]
    if booster.feature_name() != list(selected):
        raise BusinessError(f"模型特征名与指标终筛(final_var_select)保留清单不一致: "
                            f"模型 {booster.feature_name()} vs 清单 {selected}",
                            "重跑正式建模评估(model_train_eval,tools/model_train.py)后再重跑本步")
    results = {"model_path": str(path)}
    return results, {"model_path": str(path)}


if __name__ == "__main__":
    cli_main(STEP, TOOL, model_save)