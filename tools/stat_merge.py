# -*- coding: utf-8 -*-
# tools/stat_merge.py — 统计量宽表合并(stat_wide_merge)与统计量宽表补齐(stat_wide_complete),同一工具两次调用
# 口径见 AGENT/stats_agent.md「步骤详细口径」
# merge 已实现:三统计信封剔明细列后按 file_name+feature 合并;集合一致性校验(2026-12-03 裁决):
# 三表 (file_name, feature) 集合必须完全一致,不一致 → invalid_data(退出码 4),不做静默 null 兜底
# complete 已实现(第 12 项):簇号/gain 并入宽表,剔除指标填 null;严格集合校验(2026-12-04 裁决):
# 两上游 feature 集合须一致且等于初筛存活集合,不一致 → invalid_data(退出码 4)
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common import paths
from common.artifact import InvalidDataError, cli_main, read_latest
from common.io_utils import load_table

TOOL = "tools/stat_merge.py"

STEPS = ("missing_single_stats", "iv_decay_stats", "psi_stats")
KEY = ["file_name", "feature"]


def stat_merge(cfg, run_id):
    """合并缺失单一值/IV衰减率/PSI 统计为统计量宽表,落 data/{run_id}_stat_wide.csv。
    本步零 config 键;不产出 kept/reason,不预留瀑布表键"""
    frames = []
    for step in STEPS:
        df = pd.DataFrame(read_latest(run_id, step)["results"]["features"])
        df = df.drop(columns=[c for c in ("bins", "monthly_detail", "warning") if c in df.columns])
        frames.append(df)
    base = set(frames[0][KEY].itertuples(index=False, name=None))
    for step, df in zip(STEPS[1:], frames[1:]):
        cur = set(df[KEY].itertuples(index=False, name=None))
        if cur != base:
            raise InvalidDataError(
                f"{step} 与 {STEPS[0]} 的指标集合不一致,差异(file_name, feature): {sorted(base ^ cur)}",
                "核对三统计步骤是否基于同一宽表与列角色表,重跑不一致的上游步骤后再重跑本步")
    wide = frames[0]
    for df in frames[1:]:
        wide = wide.merge(df, on=KEY, how="outer")
    out = paths.data_path(run_id, f"{run_id}_stat_wide.csv")
    wide.to_csv(out, index=False)
    stat_columns = [c for c in wide.columns if c not in KEY]
    # waterfall 键不预留:调度器以「键存在」判规则初筛完成,须由 fst_var_select 写回(scheduler._step_done 特判)
    results = {"wide_path": str(out), "n_rows": len(wide), "stat_columns": stat_columns}
    return results, {"n_rows": len(wide), "stat_columns": len(stat_columns)}


def stat_complete(cfg, run_id):
    """簇号/gain 并入统计量宽表,被规则初筛剔除指标填 null;原地更新宽表 csv。
    严格集合校验(2026-12-04 裁决):两上游 feature 集合须一致且等于初筛存活集合;本步零 config 键"""
    env = read_latest(run_id, "stat_wide_merge")
    wide = load_table(env["results"]["wide_path"])
    if "kept" not in wide.columns:
        raise InvalidDataError("统计宽表缺少 kept 列,规则初筛尚未执行",
                               "先执行规则初筛(fst_var_select,tools/fst_var_select.py)后再重跑本步")
    clusters = read_latest(run_id, "correlation_cluster")["results"]["feature_clusters"]
    importance = read_latest(run_id, "pre_model_importance")["results"]["importance"]
    cmap = {r["feature"]: r["cluster_id"] for r in clusters}
    imap = {r["feature"]: r for r in importance}
    kept = set(wide.loc[wide["kept"].astype(str) == "True", "feature"])
    for step, s in (("correlation_cluster", set(cmap)), ("pre_model_importance", set(imap))):
        if s != kept:
            raise InvalidDataError(
                f"{step} 指标集合与初筛存活集合不一致,差异 feature: {sorted(s ^ kept)}",
                "核对相关性聚簇/预模型重要度与规则初筛是否基于同一宽表,重跑不一致的上游步骤后再重跑本步")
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
    # 预解析 --phase 并从 sys.argv 剥离:cli_main 的 argparse 只认 --config/--run-id,
    # 不剥离会报未知参数错误退出、无状态行(协议 4.3)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--phase", required=True, choices=["merge", "complete"])
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    if args.phase == "merge":
        cli_main("stat_wide_merge", TOOL, stat_merge)
    else:
        cli_main("stat_wide_complete", TOOL, stat_complete)