# -*- coding: utf-8 -*-
# tools/stat_merge.py — 统计量宽表合并(stat_wide_merge)与统计量宽表补齐(stat_wide_complete),同一工具两次调用
# 口径见 AGENT/stats_agent.md「步骤详细口径」
# merge 已实现:三统计信封剔明细列后按 file_name+feature 合并;集合一致性校验(2026-12-03 裁决):
# 三表 (file_name, feature) 集合必须完全一致,不一致 → invalid_data(退出码 4),不做静默 null 兜底
# complete 仍为 stub(第 12 项实现)
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import InvalidDataError, cli_main, read_latest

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
    out = Path("data") / f"{run_id}_stat_wide.csv"
    wide.to_csv(out, index=False)
    stat_columns = [c for c in wide.columns if c not in KEY]
    # waterfall 键不预留:调度器以「键存在」判规则初筛完成,须由 var_screen 写回(scheduler._step_done 特判)
    results = {"wide_path": str(out), "n_rows": len(wide), "stat_columns": stat_columns}
    return results, {"n_rows": len(wide), "stat_columns": len(stat_columns)}


def stat_complete(cfg, run_id):
    """簇号/gain 并入统计量宽表,被规则初筛剔除指标填 null。
    返回 (results, summary)。待实现"""
    raise NotImplementedError("stat_merge 统计量宽表补齐待实现")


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