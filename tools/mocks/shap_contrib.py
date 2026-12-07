# -*- coding: utf-8 -*-
# tools/mocks/shap_contrib.py — SHAP贡献分析(shap_contrib_analysis)MOCK:
# 读 MOCK bayes_search 信封 trials(已按目标值降序),取前 shap_top_n 行;
# 漂移数值由 TPE_seed 种子 RNG 确定性伪造,share/share_delta 公式与真实实现同口径;
# llm_advice 为确定性占位文本(MOCK 不调 LLM),信封 schema 与真实实现一致
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import cli_main, read_latest

STEP = "shap_contrib_analysis"
TOOL = "tools/shap_contrib.py"


def shap_contrib(cfg, run_id):
    env = read_latest(run_id, "bayes_search")
    feats = env["results"]["features"]
    top_n = cfg.get("shap_top_n", 20)
    top = env["results"]["trials"][:top_n]
    rng = np.random.default_rng(cfg["search"]["TPE_seed"])
    rows = []
    for t in top:
        abs_t = rng.uniform(0.1, 1.0, size=len(feats))
        abs_o = rng.uniform(0.1, 1.0, size=len(feats))
        sum_t, sum_o = abs_t.sum(), abs_o.sum()
        table = []
        for j, f in enumerate(feats):
            share_t, share_o = abs_t[j] / sum_t, abs_o[j] / sum_o
            table.append({"feature": f,
                          "mean_shap_test": float(abs_t[j] * rng.uniform(-1, 1)),
                          "mean_shap_oot": float(abs_o[j] * rng.uniform(-1, 1)),
                          "mean_abs_shap_test": float(abs_t[j]), "mean_abs_shap_oot": float(abs_o[j]),
                          "share_test": float(share_t), "share_oot": float(share_o),
                          "share_delta": float(abs(share_o - share_t))})
        deltas = [r["share_delta"] for r in table]
        jmax = int(np.argmax(deltas))
        rows.append({"trial_id": t["trial_id"], "drift_table": table,
                     "shap_max_drift_ratio": float(deltas[jmax]),
                     "shap_max_drift_feature": feats[jmax],
                     "shap_mean_share_delta": float(np.mean(deltas))})
    cross = []
    for j, f in enumerate(feats):
        vals = [r["drift_table"][j]["share_delta"] for r in rows]
        cross.append({"feature": f, "mean_share_delta": float(np.mean(vals)),
                      "max_share_delta": float(max(vals))})
    cross.sort(key=lambda r: -r["mean_share_delta"])
    results = {"shap_top_n": top_n, "sort_rules": cfg.get("params_sort_rules"),
               "trials": rows, "cross_trial": cross,
               "llm_advice": {"text": "MOCK:确定性调整建议占位,漂移明细见 drift_table/cross_trial",
                              "note": "仅参考建议，不构成决策"}}
    summary = {"n_trials_analyzed": len(rows), "top_drift_feature": cross[0]["feature"],
               "max_share_delta": cross[0]["max_share_delta"]}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, shap_contrib, ["shap_top_n", "params_sort_rules", "search.TPE_seed"])