# -*- coding: utf-8 -*-
# tools/mocks/correlation.py — MOCK:相关性聚簇(correlation_cluster),仅初筛存活指标
# 皮尔森为确定性假值:f0_02 与 f0_03 相关 0.9 归同簇,其余 0.05;|r|>corr_cluster_r 并查集归簇
# 口径见 AGENT/stats_agent.md「步骤详细口径」
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main
from mocks._helpers import survivors

TOOL = "tools/mocks/correlation.py"


def correlation(cfg, run_id):
    """MOCK 聚簇:两两假 r,超阈值并查集合并;簇号按首现顺序 1..n,单例自成一簇"""
    feats = survivors(run_id)
    thr = cfg.get("corr", {}).get("corr_cluster_r", 0.8)
    parent = {f: f for f in feats}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pairs = []
    for i, a in enumerate(feats):
        for b in feats[i + 1:]:
            r = 0.9 if {a, b} == {"f0_02", "f0_03"} else 0.05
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
    cli_main("correlation_cluster", TOOL, correlation, param_keys=["corr.corr_cluster_r"])