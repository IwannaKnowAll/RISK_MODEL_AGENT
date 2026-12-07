# -*- coding: utf-8 -*-
# tools/shap_contrib.py — SHAP贡献分析(shap_contrib_analysis),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 候选:读 bayes_search 信封 trials,复用 eval_tables.rank_trials(同 params_sort_rules)取 TOP shap_top_n
# 重训:逐 trial 复用 bayes_search.train_trial(口径完全一致,不重写训练逻辑)
# SHAP:booster.predict(pred_contrib=True)(LightGBM 内置精确 TreeSHAP),raw margin 上计算,test/oot 两群体
# llm_advice 由建模 Agent 读漂移表调 LLM 产出写回(AGENTS.md 3.1 例外二),本工具置 null 占位
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

import bayes_search as bs
from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.eval_tables import rank_trials
from common.stats_io import load_wide

STEP = "shap_contrib_analysis"
TOOL = "tools/shap_contrib.py"


def drift_table(contrib_test, contrib_oot, features):
    """纯函数:两群体贡献矩阵(n×(d+1),末列 bias 期望值,不入漂移统计)→ drift_table 行 + 摘要 3 列。
    share=群体内 mean_abs_shap 占比,share_delta=|share_oot−share_test|;
    任一群体 Σmean_abs_shap=0 → share/share_delta 与摘要 3 列置 null(调用方补 warning)。
    返回 (rows, shap_max_drift_ratio, shap_max_drift_feature, shap_mean_share_delta)"""
    d = len(features)
    ct = np.asarray(contrib_test, dtype=float)[:, :d]
    co = np.asarray(contrib_oot, dtype=float)[:, :d]
    mean_t, mean_o = ct.mean(axis=0), co.mean(axis=0)
    abs_t, abs_o = np.abs(ct).mean(axis=0), np.abs(co).mean(axis=0)
    sum_t, sum_o = abs_t.sum(), abs_o.sum()
    degenerate = sum_t == 0 or sum_o == 0
    rows = []
    for j, f in enumerate(features):
        row = {"feature": f,
               "mean_shap_test": float(mean_t[j]), "mean_shap_oot": float(mean_o[j]),
               "mean_abs_shap_test": float(abs_t[j]), "mean_abs_shap_oot": float(abs_o[j])}
        if degenerate:
            row.update({"share_test": None, "share_oot": None, "share_delta": None})
        else:
            share_t, share_o = abs_t[j] / sum_t, abs_o[j] / sum_o
            row.update({"share_test": float(share_t), "share_oot": float(share_o),
                        "share_delta": float(abs(share_o - share_t))})
        rows.append(row)
    if degenerate:
        return rows, None, None, None
    deltas = [r["share_delta"] for r in rows]
    jmax = int(np.argmax(deltas))  # argmax 取首个最大值 → 并列按 features 顺序
    return rows, float(deltas[jmax]), features[jmax], float(np.mean(deltas))


def cross_trial_table(trial_rows, features):
    """跨 TOP trials 逐特征汇总 {feature, mean_share_delta, max_share_delta},
    按 mean_share_delta 降序、并列按 features 顺序(稳定排序);全退化 → None"""
    out = []
    for j, f in enumerate(features):
        vals = [r["drift_table"][j]["share_delta"] for r in trial_rows
                if r["drift_table"] is not None and r["drift_table"][j]["share_delta"] is not None]
        if not vals:
            return None
        out.append({"feature": f, "mean_share_delta": float(np.mean(vals)),
                    "max_share_delta": float(max(vals))})
    out.sort(key=lambda r: -r["mean_share_delta"])
    return out


def shap_contrib(cfg, run_id):
    """TOP shap_top_n trials 逐 trial 重训算 test/oot 贡献漂移。返回 (results, summary)"""
    p = bs._params(cfg)  # 复用寻参校验:重训所需 search_space/test_size/num_boost_round/early_stopping_rounds 同口径
    top_n = bs._pos_int(bs._need(cfg, "shap_top_n", "shap_top_n"), "shap_top_n")
    sort_rules = bs._need(cfg, "params_sort_rules", "params_sort_rules")
    if not isinstance(sort_rules, list) or not sort_rules:
        raise BusinessError(f"params_sort_rules 非法:{sort_rules!r},须为非空列表",
                            "修正 run config 的 params_sort_rules 后重跑本步", code="invalid_param")
    env = read_latest(run_id, "bayes_search")
    feats = env["results"]["features"]
    top = rank_trials(env["results"]["trials"], sort_rules, top_n)  # 排序 metric 缺失/null → business_error
    wide = load_wide(run_id)
    for f in feats:
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑本步")
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    is_base = (wide["split"] == "base_data").to_numpy()
    is_oot = (wide["split"] == "test_data").to_numpy()
    X_base, y_base = wide.loc[is_base, feats], y[is_base]
    if len(y_base) == 0 or len(np.unique(y_base)) < 2:
        raise InvalidDataError("base_data 空集或标签单一类别,无法划分 train/test",
                               "核对宽表连接(data_join)的 split 列与标签后重跑本步")
    X_oot, y_oot = wide.loc[is_oot, feats], y[is_oot]
    oot_ok = len(y_oot) > 0 and len(np.unique(y_oot)) >= 2
    rows, warning = [], None
    if not oot_ok:
        for r in top:
            rows.append({"trial_id": r["trial_id"], "drift_table": None,
                         "shap_max_drift_ratio": None, "shap_max_drift_feature": None,
                         "shap_mean_share_delta": None})
        warning = "oot 空集或标签单一类别,drift_table/摘要3列/cross_trial/llm_advice 置 null"
    else:
        for r in top:
            params = {k: r[k] for k in p["search_space"]}
            booster, best_it, _, idx_te = bs.train_trial(params, X_base, y_base, p)
            ct = booster.predict(X_base.iloc[idx_te], num_iteration=best_it, pred_contrib=True)
            co = booster.predict(X_oot, num_iteration=best_it, pred_contrib=True)
            table, mx, mxf, mean_d = drift_table(ct, co, feats)
            rows.append({"trial_id": r["trial_id"], "drift_table": table,
                         "shap_max_drift_ratio": mx, "shap_max_drift_feature": mxf,
                         "shap_mean_share_delta": mean_d})
            if mx is None:
                warning = "存在 trial Σmean_abs_shap=0,share/share_delta 与摘要3列置 null"
    cross = cross_trial_table(rows, feats) if oot_ok else None
    results = {"shap_top_n": top_n, "sort_rules": sort_rules, "trials": rows,
               "cross_trial": cross, "llm_advice": None}  # llm_advice 由建模 Agent 写回
    if warning:
        results["warning"] = warning
    summary = {"n_trials_analyzed": len(rows),
               "top_drift_feature": cross[0]["feature"] if cross else None,
               "max_share_delta": cross[0]["max_share_delta"] if cross else None}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, shap_contrib,
             ["shap_top_n", "params_sort_rules", "search.search_space",
              "search.num_boost_round", "search.early_stopping_rounds", "data.model_split"])