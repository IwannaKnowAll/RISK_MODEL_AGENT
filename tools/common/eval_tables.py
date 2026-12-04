# -*- coding: utf-8 -*-
# tools/common/eval_tables.py — score 评估共用函数(LIFT/指标列/分布形态/排序性/分箱表),
# 贝叶斯寻参(bayes_search)与正式建模评估(model_train_eval)共用,口径见 AGENT/modeling_agent.md「score 口径」
import math

import numpy as np
from scipy.stats import skew as _skew

from .artifact import BusinessError  # 相对导入:异常类身份跟随导入方命名空间(common.* / tools.common.*),跨层捕获不失配
from common.binning import apply_bins, equal_freq_bins
from common.metrics import auc, ks


def rank_trials(trials, sort_rules, top_n):
    """超参评价(hyperparam_choose,口径见 AGENT/modeling_agent.md「超参评价规则」):
    每行加 status 列(overfit=true→Fail 否则 Success,无硬淘汰);
    综合分 = Σ weight × metric 列值,降序,并列按 trial_id 升序;取前 top_n 行。
    排序 metric 列缺失或任一行该列值为 null → BusinessError(退出码 2),不猜默认值。
    返回候选行 = trials 全列纯抽取 + status,不改入参"""
    for rule in sort_rules:
        metric = rule["metric"]
        for row in trials:
            if metric not in row or row[metric] is None:
                raise BusinessError(
                    message=f"排序指标 {metric} 在 trial_id={row.get('trial_id')} 行缺失或为 null",
                    hint="检查 params_sort_rules 的 metric 列名与 bayes_search trials 指标列后重跑",
                )
    rows = []
    for row in trials:
        r = dict(row)  # 拷贝,不污染上游信封 trials
        r["status"] = "Fail" if row.get("overfit") else "Success"
        composite = sum(rule["weight"] * row[rule["metric"]] for rule in sort_rules)
        rows.append((composite, r))
    rows.sort(key=lambda t: (-t[0], t[1]["trial_id"]))  # 综合分降序,并列 trial_id 升序
    return [r for _, r in rows[:top_n]]


def lift(y_arr, score, points):
    """top p% 提升度:按分数升序取前 k=max(1,ceil(p*n)) 个(分数最低=风险最高),lift=子集坏率/整体坏率"""
    y_sorted = y_arr[np.argsort(score, kind="stable")]
    base_rate = float(y_arr.mean())
    n = len(y_arr)
    out = {}
    for p in points:
        k = max(1, math.ceil(p * n))
        out[f"{int(round(p * 100))}pct"] = float(y_sorted[:k].mean()) / base_rate
    return out


def metric_cols(y_arr, score, points):
    """KS/AUC/LIFT 指标列:AUC/KS 传 -score(分数越大坏率越低),int 截断同分 ties 由 sklearn 处理"""
    out = {"ks": ks(y_arr, -score), "auc": auc(y_arr, -score)}
    for pct, v in lift(y_arr, score, points).items():
        out[f"lift_{pct}"] = v
    return out


def shape_stats(score, rules):
    """分布形态:分位跨度/偏度/单一整数分最大堆积占比;三标签可并存「|」连接,均未命中「正常」。
    阈值来自 config「shape_rules」:q_low/q_high/spread_min/pile_max/skew_max"""
    s = np.asarray(score)
    q_low = float(np.quantile(s, rules["q_low"]))
    q_high = float(np.quantile(s, rules["q_high"]))
    spread = q_high - q_low
    skew = float(_skew(s))  # 默认有偏偏度
    _, counts = np.unique(s, return_counts=True)
    pile_ratio = float(counts.max()) / len(s)
    labels = []
    if spread < rules["spread_min"]:
        labels.append("高度集中")
    if pile_ratio > rules["pile_max"]:
        labels.append("边界堆积")
    if abs(skew) > rules["skew_max"]:
        labels.append("长尾偏斜")
    return {"q_low": q_low, "q_high": q_high, "spread": spread, "skew": skew,
            "pile_ratio": pile_ratio, "shape": "|".join(labels) if labels else "正常"}


def rank_label(y_arr, score, n_bins):
    """排序性:score 升序等频 n_bins 箱,坏率随分数上升非增 → 「单调递减」,否则「共n箱不单调」(n=相邻违反次数)"""
    edges = equal_freq_bins(score, n_bins)
    codes = apply_bins(score, edges)
    rates = []
    for i in range(len(edges) - 1):
        mask = codes == i
        total = int(mask.sum())
        rates.append(float(y_arr[mask].sum()) / total if total else 0.0)
    n = sum(1 for i in range(len(rates) - 1) if rates[i + 1] > rates[i])
    return "单调递减" if n == 0 else f"共{n}箱不单调"


def bin_table(y_arr, score, n_bins):
    """分数自身等频 n_bins 箱表:箱号/区间/样本/坏数/坏率/累计占比/lift(坏率/整体坏率)"""
    edges = equal_freq_bins(score, n_bins)
    codes = apply_bins(score, edges)
    overall = float(y_arr.mean())
    rows, cum = [], 0
    for i in range(len(edges) - 1):
        mask = codes == i
        total, bad = int(mask.sum()), int(y_arr[mask].sum())
        cum += total
        bad_rate = bad / total if total else 0.0
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "bad_rate": round(bad_rate, 6),
                     "cum_sample_ratio": round(cum / len(y_arr), 6),
                     "lift": round(bad_rate / overall, 6)})
    return rows


def dist_stats(y_arr, score, rules, n_bins):
    """分布统计:shape_stats 数值(round 6)+ shape/rank 标签"""
    out = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in shape_stats(score, rules).items()}
    out["rank"] = rank_label(y_arr, score, n_bins)
    return out