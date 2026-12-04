# -*- coding: utf-8 -*-
# tools/correlation.py — 相关性聚簇(correlation_cluster),口径见 AGENT/stats_agent.md「步骤详细口径」
# 仅初筛存活指标:两两皮尔森(成对完整观测,直调 scipy),|r|>corr_cluster_r 并查集归簇,不直接剔除
# 裁决(2026-12-03):退化对(完整观测<2 或对内零方差)直接跳过,不入 corr_pairs、不并簇;阈值合法域 (0,1]
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

from scipy.stats import pearsonr

from common.artifact import BusinessError, cli_main
from common.stats_io import load_wide, survivors

STEP = "correlation_cluster"
TOOL = "tools/correlation.py"


def _threshold(cfg):
    """corr.corr_cluster_r 缺参/非法参校验(AGENT/stats_agent.md「缺参引导」),失败落 errors/ 退出码 2"""
    thr = cfg.get("corr", {}).get("corr_cluster_r")
    if thr is None:
        raise BusinessError("缺少 corr.corr_cluster_r 参数",
                            "在 run config 补全 corr.corr_cluster_r 后重跑本步", code="missing_param")
    if isinstance(thr, bool) or not isinstance(thr, (int, float)) or not 0 < thr <= 1:
        raise BusinessError(f"corr_cluster_r 非法:{thr!r},须为 (0,1] 内数值",
                            "修正 run config 的 corr.corr_cluster_r 后重跑本步", code="invalid_param")
    return thr


def correlation(cfg, run_id):
    """初筛存活指标两两皮尔森(成对完整观测);退化对跳过;|r|>阈值并查集合并。
    簇号按首现顺序 1..n,单例自成一簇;输出相关矩阵摘要 + 簇列表,供指标终筛(final_var_select)决策"""
    thr = _threshold(cfg)
    feats = survivors(run_id)
    wide = load_wide(run_id)
    parent = {f: f for f in feats}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pairs = []
    for i, a in enumerate(feats):
        for b in feats[i + 1:]:
            sub = wide[[a, b]].dropna()
            if len(sub) < 2 or sub[a].nunique() < 2 or sub[b].nunique() < 2:
                continue  # 退化对:皮尔森无定义,直接跳过(2026-12-03 裁决)
            r = float(pearsonr(sub[a], sub[b])[0])
            pairs.append({"feature_a": a, "feature_b": b, "r": r})
            if abs(r) > thr:
                parent[find(a)] = find(b)
    groups = {}
    for f in feats:
        groups.setdefault(find(f), []).append(f)
    clusters = [{"cluster_id": i + 1, "features": fs} for i, fs in enumerate(groups.values())]
    fmap = {f: c["cluster_id"] for c in clusters for f in c["features"]}
    results = {"threshold": thr, "corr_pairs": pairs, "clusters": clusters,
               "feature_clusters": [{"feature": f, "cluster_id": fmap[f]} for f in feats]}
    return results, {"features": len(feats), "clusters": len(clusters)}


if __name__ == "__main__":
    cli_main(STEP, TOOL, correlation, param_keys=["corr.corr_cluster_r"])