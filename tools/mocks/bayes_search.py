# -*- coding: utf-8 -*-
# tools/mocks/bayes_search.py — MOCK:贝叶斯寻参(bayes_search),口径见 AGENT/modeling_agent.md
# 确定性假 trials:参数按 search_space 尺度采样(seed=search.TPE_seed),指标由同一 rng 派生
# 目标值按 search.objective 计算,|train_auc-test_auc|>auc_gap_max 判过拟合施加惩罚;按目标值降序,trials[0] 最优
# metrics 含形态/排序判断列(常量假值,对齐真实实现 trials 行 schema)
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import cli_main, read_latest

TOOL = "tools/mocks/bayes_search.py"


def _sample(rng, spec):
    """按尺度采样单参数:int=整数、log=对数均匀、uniform=均匀"""
    lo, hi, scale = spec
    if scale == "int":
        return int(rng.integers(lo, hi + 1))
    if scale == "log":
        return round(float(math.exp(rng.uniform(math.log(lo), math.log(hi)))), 6)
    return round(float(rng.uniform(lo, hi)), 6)


def bayes_search(cfg, run_id):
    """MOCK 寻参:特征=指标终筛(final_var_select)selected;产 best_params/top_n trials/study 摘要"""
    feats = read_latest(run_id, "final_var_select")["results"]["selected"]
    scfg = cfg["search"]
    rng = np.random.default_rng(scfg["TPE_seed"])
    trials = []
    for i in range(scfg["n_trials"]):
        params = {k: _sample(rng, spec) for k, spec in scfg["search_space"].items()}
        test_auc = round(0.70 + 0.10 * float(rng.random()), 6)
        test_ks = round(0.30 + 0.20 * float(rng.random()), 6)
        gap = round(float(rng.uniform(0.0, 0.08)), 6)  # 部分 trial 超 auc_gap_max,触发惩罚
        metrics = {"train_auc": round(min(test_auc + gap, 0.99), 6),
                   "test_auc": test_auc,
                   "train_ks": round(test_ks + gap, 6),
                   "test_ks": test_ks,
                   "train_shape": "正常", "test_shape": "正常", "oot_shape": "正常",
                   "train_rank": "单调递减", "test_rank": "单调递减", "oot_rank": "单调递减"}
        value = eval(scfg["objective"], {"__builtins__": {}}, dict(metrics))
        overfit = abs(metrics["train_auc"] - metrics["test_auc"]) > scfg["auc_gap_max"]
        if overfit:
            value -= 1.0  # 过拟合惩罚
        trials.append({"trial_id": i, "params": params, "metrics": metrics,
                       "objective_value": round(value, 6), "overfit": overfit})
    trials.sort(key=lambda t: -t["objective_value"])  # stable,并列保持采样序,确定性
    top = trials[:cfg.get("top_n_trials", 20)]
    best = trials[0]
    results = {"features": feats, "best_params": best["params"], "trials": top,
               "study": {"n_trials": scfg["n_trials"], "objective": scfg["objective"],
                         "TPE_seed": scfg["TPE_seed"],
                         "best_trial_id": best["trial_id"], "best_value": best["objective_value"]}}
    summary = {"features": len(feats), "n_trials": scfg["n_trials"], "top_n": len(top),
               "best_trial_id": best["trial_id"], "best_value": best["objective_value"]}
    return results, summary


if __name__ == "__main__":
    cli_main("bayes_search", TOOL, bayes_search,
             param_keys=["search.n_trials", "search.objective", "search.auc_gap_max",
                         "search.TPE_seed", "search.search_space", "top_n_trials"])