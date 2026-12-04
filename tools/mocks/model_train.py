# -*- coding: utf-8 -*-
# tools/mocks/model_train.py — MOCK:正式建模评估(model_train_eval),口径见 AGENT/modeling_agent.md
# 读超参挑选(hyperparam_choose)chosen_params;AUC/KS 为确定性假值(oot 与预模型重要度参考值一致)
# 假分数=终筛特征分位秩均值(确定性,无模型);oot 等频分箱表取假分数真实分位点;score_psi 按分箱占比公式计算
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import cli_main, read_latest
from mocks._helpers import load_wide

TOOL = "tools/mocks/model_train.py"

METRICS = {"train": {"auc": 0.82, "ks": 0.52},
           "test": {"auc": 0.79, "ks": 0.47},
           "oot": {"auc": 0.78, "ks": 0.45}}


def _psi(base_score, oot_score, k):
    """PSI:base 分位点定箱,占比截断 1e-6,Σ(p_oot-p_base)*ln(p_oot/p_base)"""
    edges = np.unique(np.quantile(base_score, np.linspace(0, 1, k + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    pb = np.histogram(base_score, bins=edges)[0] / len(base_score)
    po = np.histogram(oot_score, bins=edges)[0] / len(oot_score)
    pb, po = np.clip(pb, 1e-6, None), np.clip(po, 1e-6, None)
    return round(float(np.sum((po - pb) * np.log(po / pb))), 6)


def model_train(cfg, run_id):
    """MOCK 建模评估:metrics_by_split 固定假值 + oot 等频分箱表 + 分数 PSI"""
    chosen = read_latest(run_id, "hyperparam_choose")["results"]["chosen_params"]
    feats = read_latest(run_id, "final_var_select")["results"]["selected"]
    wide = load_wide(run_id)
    dcfg = cfg["data"]
    score = wide[feats].rank(pct=True).mean(axis=1)  # 确定性假分数
    is_oot = wide[dcfg["month_col"]] >= dcfg["split_col"]
    base_score = score[~is_oot].to_numpy()
    oot = wide[is_oot]
    oot_score = score[is_oot].to_numpy()
    k = cfg.get("binning", {}).get("eval_bins", 10)
    edges = np.unique(np.quantile(oot_score, np.linspace(0, 1, k + 1)))
    idx = np.clip(np.searchsorted(edges, oot_score, side="right") - 1, 0, len(edges) - 2)
    y = oot[dcfg["target_col"]].to_numpy()
    overall_bad = float(y.mean()) or 1e-6
    rows, cum = [], 0
    for i in range(len(edges) - 1):
        mask = idx == i
        total, bad = int(mask.sum()), int(y[mask].sum())
        cum += total
        bad_rate = bad / total if total else 0.0
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "bad_rate": round(bad_rate, 6),
                     "cum_sample_ratio": round(cum / len(oot), 6),
                     "lift": round(bad_rate / overall_bad, 6)})
    score_psi = _psi(base_score, oot_score, cfg.get("binning", {}).get("psi_bins", 10))
    results = {"chosen_params": chosen, "metrics_by_split": METRICS,
               "oot_bin_table": rows, "score_psi": score_psi}
    summary = {"oot_auc": METRICS["oot"]["auc"], "oot_ks": METRICS["oot"]["ks"],
               "score_psi": score_psi, "oot_rows": len(oot)}
    return results, summary


if __name__ == "__main__":
    cli_main("model_train_eval", TOOL, model_train,
             param_keys=["binning.eval_bins", "binning.psi_bins",
                         "data.split_col", "data.month_col", "data.target_col"])