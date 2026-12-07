# -*- coding: utf-8 -*-
# tools/mocks/lgbm_importance.py — MOCK:预模型重要度(pre_model_importance),仅初筛存活指标
# gain 为按列名语义的确定性假值,gain_ratio 归一化按占比降序;K 折字段按 gain>0 全折入模假值;cv AUC/KS 固定参考值
# 口径见 AGENT/stats_agent.md「步骤详细口径」
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main
from mocks._helpers import survivors

TOOL = "tools/mocks/lgbm_importance.py"

GAIN = {"f0_01": 1000.0, "f0_02": 600.0, "f0_03": 550.0, "f0_04": 400.0,
        "score_01": 300.0, "score_02": 250.0, "score_03": 200.0, "score_04": 150.0}


def lgbm_importance(cfg, run_id):
    """MOCK 重要度:固定 gain 表,未知列 100;归一化占比降序编 rank;gain>0 视为全折入模"""
    k = cfg["lgbm"]["kfold"]["n_splits"]
    feats = survivors(run_id)
    gains = {f: GAIN.get(f, 100.0) for f in feats}
    total = sum(gains.values()) or 1.0
    ordered = sorted(feats, key=lambda f: -gains[f])
    rows = [{"feature": f, "gain": gains[f], "gain_ratio": gains[f] / total, "rank": i + 1,
             "gain_pos_folds": k if gains[f] > 0 else 0,
             "fold_inclusion_rate": 1.0 if gains[f] > 0 else 0.0}
            for i, f in enumerate(ordered)]
    results = {"importance": rows, "cv_auc": 0.78, "cv_ks": 0.45}
    return results, {"features": len(rows), "cv_auc": 0.78, "cv_ks": 0.45}


if __name__ == "__main__":
    cli_main("pre_model_importance", TOOL, lgbm_importance,
             param_keys=["lgbm.pre_model_params", "lgbm.kfold"])