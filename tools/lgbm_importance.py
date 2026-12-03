# -*- coding: utf-8 -*-
# tools/lgbm_importance.py — 预模型重要度(pre_model_importance),口径见 AGENT/stats_agent.md「步骤详细口径」
# 仅初筛存活指标:train+test 训练、oot 验证;固定 pre_model_params(含 num_iterations/seed/deterministic),不寻参不早停
# 裁决(2026-12-03):oot 空集或标签单一类别 → AUC/KS 置 null+warning;总 gain=0 → gain_ratio 全 0 正常落库
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import lightgbm as lgb
import numpy as np

from common.artifact import BusinessError, InvalidDataError, cli_main
from common.metrics import auc, ks
from common.stats_io import load_wide, survivors

STEP = "pre_model_importance"
TOOL = "tools/lgbm_importance.py"


def _params(cfg):
    """lgbm.pre_model_params 缺参/非法参校验(AGENT/stats_agent.md「缺参引导」),失败落 errors/ 退出码 2"""
    p = cfg.get("lgbm", {}).get("pre_model_params")
    if p is None:
        raise BusinessError("缺少 lgbm.pre_model_params 参数",
                            "在 run config 补全 lgbm.pre_model_params 后重跑本步", code="missing_param")
    if not isinstance(p, dict) or not p:
        raise BusinessError(f"pre_model_params 非法:{p!r},须为非空 dict",
                            "修正 run config 的 lgbm.pre_model_params 后重跑本步", code="invalid_param")
    it = p.get("num_iterations")
    if it is None:
        raise BusinessError("缺少 lgbm.pre_model_params.num_iterations 参数",
                            "在 run config 的 lgbm.pre_model_params 补全 num_iterations 后重跑本步",
                            code="missing_param")
    if isinstance(it, bool) or not isinstance(it, int) or it < 1:
        raise BusinessError(f"num_iterations 非法:{it!r},须为正整数",
                            "修正 run config 的 lgbm.pre_model_params.num_iterations 后重跑本步",
                            code="invalid_param")
    return p


def lgbm_importance(cfg, run_id):
    """train+test 训练、oot 验证;固定 pre_model_params,不寻参、不早停调参。
    输出 {feature, gain, gain_ratio, rank} 按 gain 降序(并列按存活顺序)+ 预模型 oot AUC/KS 参考"""
    params = _params(cfg)
    feats = survivors(run_id)
    wide = load_wide(run_id)
    for f in feats:
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑预模型重要度(pre_model_importance)")
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    is_base = (wide["split"] == "base_data").to_numpy()  # train+test
    is_oot = (wide["split"] == "test_data").to_numpy()   # oot
    dtrain = lgb.Dataset(wide.loc[is_base, feats], label=y[is_base])
    booster = lgb.train(params, dtrain, num_boost_round=params["num_iterations"])
    gains = booster.feature_importance(importance_type="gain")
    total = float(gains.sum())
    order = sorted(range(len(feats)), key=lambda i: -gains[i])  # 稳定排序,并列按存活顺序
    rows = [{"feature": feats[i], "gain": float(gains[i]),
             "gain_ratio": float(gains[i]) / total if total > 0 else 0.0, "rank": r + 1}
            for r, i in enumerate(order)]
    results = {"importance": rows, "oot_auc": None, "oot_ks": None}
    y_oot = y[is_oot]
    if len(y_oot) == 0 or len(np.unique(y_oot)) < 2:
        results["warning"] = "oot 空集或标签单一类别,AUC/KS 置 null"
    else:
        pred = booster.predict(wide.loc[is_oot, feats])
        results["oot_auc"] = auc(y_oot, pred)
        results["oot_ks"] = ks(y_oot, pred)
    return results, {"features": len(rows), "oot_auc": results["oot_auc"], "oot_ks": results["oot_ks"]}


if __name__ == "__main__":
    cli_main(STEP, TOOL, lgbm_importance, param_keys=["lgbm.pre_model_params", "data.target_col"])
