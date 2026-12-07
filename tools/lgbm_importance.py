# -*- coding: utf-8 -*-
# tools/lgbm_importance.py — 预模型重要度(pre_model_importance),口径见 AGENT/stats_agent.md「步骤详细口径」
# 仅初筛存活指标:全量宽表(含 oot 行)K 折(shuffle,seed 来自 lgbm.kfold),每折训练折训练、验证折早停
# 裁决(2026-12-07,推翻 12-03「base 单次训练+oot 验证、不早停」):gain K 折求和后全特征归一得 gain_ratio,
# rank 按汇总 gain 降序(并列按存活顺序);gain_pos_folds=gain>0 折数,fold_inclusion_rate=次数/k;
# cv_auc/cv_ks=各折验证折指标均值;验证折标签单一类别 → 该折跳过不计均值,全部折无效 → null+warning;
# 总 gain=0 → gain_ratio 全 0 正常落库
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import lightgbm as lgb
import numpy as np
from sklearn.model_selection import KFold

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


def _kfold(cfg):
    """lgbm.kfold 缺参/非法参校验:n_splits>=2、seed>=0、early_stopping_rounds>=1,均须整数(bool 非法)"""
    k = cfg.get("lgbm", {}).get("kfold")
    if k is None:
        raise BusinessError("缺少 lgbm.kfold 参数",
                            "在 run config 补全 lgbm.kfold(n_splits/seed/early_stopping_rounds)后重跑本步",
                            code="missing_param")
    if not isinstance(k, dict) or not k:
        raise BusinessError(f"lgbm.kfold 非法:{k!r},须为非空 dict",
                            "修正 run config 的 lgbm.kfold 后重跑本步", code="invalid_param")
    for key, lo in (("n_splits", 2), ("seed", 0), ("early_stopping_rounds", 1)):
        v = k.get(key)
        if v is None:
            raise BusinessError(f"缺少 lgbm.kfold.{key} 参数",
                                f"在 run config 的 lgbm.kfold 补全 {key} 后重跑本步", code="missing_param")
        if isinstance(v, bool) or not isinstance(v, int) or v < lo:
            raise BusinessError(f"lgbm.kfold.{key} 非法:{v!r},须为 >= {lo} 的整数",
                                f"修正 run config 的 lgbm.kfold.{key} 后重跑本步", code="invalid_param")
    return k


def lgbm_importance(cfg, run_id):
    """全量宽表 K 折:每折训练折训练、验证折早停(early_stopping_rounds),num_iterations 作轮数上限。
    输出 {feature, gain(K 折求和), gain_ratio, rank, gain_pos_folds, fold_inclusion_rate}
    按汇总 gain 降序(并列按存活顺序)+ cv_auc/cv_ks(各折验证折指标均值)"""
    params = _params(cfg)
    kf_cfg = _kfold(cfg)
    feats = survivors(run_id)
    wide = load_wide(run_id)
    for f in feats:
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑预模型重要度(pre_model_importance)")
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    k = kf_cfg["n_splits"]
    if len(wide) < k:
        raise InvalidDataError(f"样本数 {len(wide)} 小于 n_splits={k},无法 K 折划分",
                               "调小 run config 的 lgbm.kfold.n_splits 或补充建模宽表样本后重跑本步")
    x = wide[feats]
    gains = np.zeros(len(feats))
    pos = np.zeros(len(feats), dtype=int)
    aucs, kss = [], []
    kf = KFold(n_splits=k, shuffle=True, random_state=kf_cfg["seed"])
    for tr_idx, va_idx in kf.split(x):
        dtrain = lgb.Dataset(x.iloc[tr_idx], label=y[tr_idx])
        dvalid = lgb.Dataset(x.iloc[va_idx], label=y[va_idx], reference=dtrain)
        booster = lgb.train(params, dtrain, num_boost_round=params["num_iterations"],
                            valid_sets=[dvalid],
                            callbacks=[lgb.early_stopping(kf_cfg["early_stopping_rounds"], verbose=False)])
        g = booster.feature_importance(importance_type="gain")
        gains += g
        pos += (g > 0).astype(int)
        y_va = y[va_idx]
        if len(np.unique(y_va)) >= 2:  # 验证折标签单一类别 → 该折跳过不计均值
            pred = booster.predict(x.iloc[va_idx])
            aucs.append(auc(y_va, pred))
            kss.append(ks(y_va, pred))
    total = float(gains.sum())
    order = sorted(range(len(feats)), key=lambda i: -gains[i])  # 稳定排序,并列按存活顺序
    rows = [{"feature": feats[i], "gain": float(gains[i]),
             "gain_ratio": float(gains[i]) / total if total > 0 else 0.0, "rank": r + 1,
             "gain_pos_folds": int(pos[i]), "fold_inclusion_rate": int(pos[i]) / k}
            for r, i in enumerate(order)]
    results = {"importance": rows, "cv_auc": None, "cv_ks": None}
    if aucs:
        results["cv_auc"] = float(np.mean(aucs))
        results["cv_ks"] = float(np.mean(kss))
    else:
        results["warning"] = "全部验证折标签单一类别,cv_auc/cv_ks 置 null"
    return results, {"features": len(rows), "cv_auc": results["cv_auc"], "cv_ks": results["cv_ks"]}


if __name__ == "__main__":
    cli_main(STEP, TOOL, lgbm_importance,
             param_keys=["lgbm.pre_model_params", "lgbm.kfold", "data.target_col"])