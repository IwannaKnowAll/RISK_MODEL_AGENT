# -*- coding: utf-8 -*-
# tools/final_var_select.py — 指标终筛(final_var_select),口径见 AGENT/screen_agent.md「步骤详细口径」
# 读 stat_wide_complete 后的完整统计宽表:簇内代表 + 可选 gain_ratio 剔除;产出保留/剔除全清单
# 决策点:工具产出 user_confirmed=False,确认交互走调度 paused 机制
# 裁决(2026-12-04):终筛 selected==0 正常落库空清单,交决策点裁决
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import BusinessError, InvalidDataError, cli_main
from common.rules import rule_passes, validate_rules
from common.stats_io import load_stat_wide

STEP = "final_var_select"
TOOL = "tools/final_var_select.py"
_REP_ENUM = ("iv", "importance")
_COMPLETE_COLS = ("cluster_id", "gain", "gain_ratio", "rank")


def _options(cfg):
    """corr.cluster_representative / screen_options.drop_low_importance 校验(缺参引导),
    默认值 iv/false 为 screen_agent.md 明示默认"""
    rep = cfg.get("corr", {}).get("cluster_representative", "iv")
    if rep not in _REP_ENUM:
        raise BusinessError(f"cluster_representative 非法:{rep!r},须属 {_REP_ENUM}",
                            "修正 run config 的 corr.cluster_representative 后重跑本步", code="invalid_param")
    drop = cfg.get("screen_options", {}).get("drop_low_importance", False)
    if not isinstance(drop, bool):
        raise BusinessError(f"drop_low_importance 非法:{drop!r},须为布尔值",
                            "修正 run config 的 screen_options.drop_low_importance 后重跑本步", code="invalid_param")
    return rep, drop


def final_var_select(cfg, run_id):
    """完整统计宽表终筛:初筛剔除沿用 reason;存活指标簇内按 rep_stat 降序取代表,其余去重剔除;
    drop_low_importance=true 时执行 gain_ratio exclude 规则(null 跳过);selected==0 正常落库交决策点"""
    validate_rules(cfg)
    rep, drop_low = _options(cfg)
    wide = load_stat_wide(run_id)
    if "kept" not in wide.columns:
        raise InvalidDataError("统计宽表缺少 kept 列,规则初筛尚未执行",
                               "先执行规则初筛(fst_var_select,tools/fst_var_select.py)后再重跑本步")
    missing = [c for c in _COMPLETE_COLS if c not in wide.columns]
    if missing:
        raise InvalidDataError(f"统计宽表缺少补齐列 {missing},统计量宽表补齐尚未执行",
                               "先执行统计量宽表补齐(stat_wide_complete,tools/stat_merge.py --phase complete)后再重跑本步")
    dropped = [{"feature": r.feature, "reason": r.reason or "初筛剔除"}
               for r in wide[wide["kept"] != True].itertuples()]
    alive = wide[wide["kept"] == True].copy()
    rep_stat = "iv_total" if rep == "iv" else "gain"
    selected = []
    for _, grp in alive.groupby("cluster_id"):
        grp = grp.sort_values(rep_stat, ascending=False, kind="stable")
        selected.append(grp.iloc[0]["feature"])
        for r in grp.iloc[1:].itertuples():
            dropped.append({"feature": r.feature,
                            "reason": f"簇内去重: 保留 {grp.iloc[0]['feature']}({rep_stat}={getattr(grp.iloc[0], rep_stat)})"})
    if drop_low:
        for rule in cfg["screen_rules"]:
            if rule["stat"] != "gain_ratio" or rule["level"] != "exclude":
                continue
            for f in list(selected):
                v = float(wide.loc[wide["feature"] == f, "gain_ratio"].iloc[0])
                if pd.isna(v):
                    continue  # null 跳过判定
                if not rule_passes(v, rule["op"], rule["value"]):
                    selected.remove(f)
                    dropped.append({"feature": f, "reason": f"低重要度剔除: gain_ratio={v} 不满足 {rule['op']} {rule['value']}"})
    results = {"selected": selected, "dropped": dropped, "user_confirmed": False}
    return results, {"selected": len(selected), "dropped": len(dropped)}


if __name__ == "__main__":
    cli_main(STEP, TOOL, final_var_select,
             param_keys=["screen_rules", "screen_options", "corr.cluster_representative"])
