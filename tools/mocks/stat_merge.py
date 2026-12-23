# -*- coding: utf-8 -*-
# tools/mocks/stat_merge.py — MOCK:统计量宽表合并(stat_wide_merge)与统计量宽表补齐(stat_wide_complete)
# --phase merge:三统计 artifact 按 file_name+feature 合并落 data/{run_id}_stat_wide.csv
# --phase complete:簇号/gain 并入宽表,被初筛剔除指标填 null;口径见 AGENT/stats_agent.md
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common import paths
from common.artifact import cli_main, read_latest

TOOL = "tools/mocks/stat_merge.py"


def stat_merge(cfg, run_id):
    """MOCK 合并:读三统计信封 features 列表,剔除明细列后按 file_name+feature 外连接"""
    frames = []
    for step in ("missing_single_stats", "iv_decay_stats", "psi_stats"):
        df = pd.DataFrame(read_latest(run_id, step)["results"]["features"])
        df = df.drop(columns=[c for c in ("bins", "monthly_detail", "warning") if c in df.columns])
        frames.append(df)
    wide = frames[0]
    for df in frames[1:]:
        wide = wide.merge(df, on=["file_name", "feature"], how="outer")
    out = paths.data_path(run_id, f"{run_id}_stat_wide.csv")
    wide.to_csv(out, index=False)
    stat_columns = [c for c in wide.columns if c not in ("file_name", "feature")]
    # waterfall 键不预留:调度器以「键存在」判规则初筛完成,须由 fst_var_select 写回(scheduler._step_done 特判)
    results = {"wide_path": str(out), "n_rows": len(wide), "stat_columns": stat_columns}
    return results, {"n_rows": len(wide), "stat_columns": len(stat_columns)}


def stat_complete(cfg, run_id):
    """MOCK 补齐:簇号 cluster_id 与 gain/gain_ratio/rank 按 feature 并入;初筛剔除指标无映射自然填 null"""
    env = read_latest(run_id, "stat_wide_merge")
    wide = pd.read_csv(env["results"]["wide_path"])
    clusters = read_latest(run_id, "correlation_cluster")["results"]["feature_clusters"]
    importance = read_latest(run_id, "pre_model_importance")["results"]["importance"]
    cmap = {r["feature"]: r["cluster_id"] for r in clusters}
    imap = {r["feature"]: r for r in importance}
    wide["cluster_id"] = wide["feature"].map(cmap)
    for col in ("gain", "gain_ratio", "rank", "gain_pos_folds", "fold_inclusion_rate"):
        wide[col] = wide["feature"].map(lambda f, c=col: imap.get(f, {}).get(c))
    out = env["results"]["wide_path"]
    wide.to_csv(out, index=False)
    null_filled = int(wide["cluster_id"].isna().sum())
    results = {"wide_path": out, "n_rows": len(wide),
               "added_columns": ["cluster_id", "gain", "gain_ratio", "rank",
                                 "gain_pos_folds", "fold_inclusion_rate"],
               "null_filled": null_filled}
    return results, {"n_rows": len(wide), "null_filled": null_filled}


if __name__ == "__main__":
    # 预解析 --phase 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--phase", required=True, choices=["merge", "complete"])
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    if args.phase == "merge":
        cli_main("stat_wide_merge", TOOL, stat_merge)
    else:
        cli_main("stat_wide_complete", TOOL, stat_complete)