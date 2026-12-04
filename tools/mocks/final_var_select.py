# -*- coding: utf-8 -*-
# tools/mocks/final_var_select.py — MOCK:指标终筛(final_var_select),口径见 AGENT/screen_agent.md
# 簇内代表按 corr.cluster_representative(默认 iv 保留簇内 iv_total 最高,可配 importance)
# drop_low_importance=true 时执行 gain_ratio 规则剔除;决策步 mock 产 user_confirmed=false,确认由用户/测试模拟写回
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import cli_main
from common.rules import rule_passes
from mocks._helpers import load_stat_wide

TOOL = "tools/mocks/final_var_select.py"


def final_var_select(cfg, run_id):
    """MOCK 终筛:初筛剔除清单沿用宽表 reason;存活指标簇内去重;可选 gain_ratio 剔除。
    输出保留/剔除全清单与逐条理由"""
    wide = load_stat_wide(run_id)
    alive = wide[wide["kept"].astype(str) == "True"].copy()
    dropped = [{"feature": r.feature, "reason": r.reason or "初筛剔除"}
               for r in wide[wide["kept"].astype(str) != "True"].itertuples()]
    rep_mode = cfg.get("corr", {}).get("cluster_representative", "iv")
    rep_stat = "gain" if rep_mode == "importance" else "iv_total"
    selected = []
    for cid, grp in alive.groupby("cluster_id"):
        grp = grp.sort_values(rep_stat, ascending=False, kind="stable")  # 并列取宽表首现,确定性
        rep = grp.iloc[0]
        selected.append(rep["feature"])
        for r in grp.iloc[1:].itertuples():
            dropped.append({"feature": r.feature,
                            "reason": f"簇{int(cid)}代表为{rep['feature']}({rep_stat}={rep[rep_stat]}),簇内去重"})
    if cfg.get("screen_options", {}).get("drop_low_importance", False):
        rowmap = alive.set_index("feature")
        for rule in cfg["screen_rules"]:
            if rule["stat"] != "gain_ratio" or rule["level"] != "exclude":
                continue
            for f in list(selected):
                v = rowmap.loc[f, "gain_ratio"]
                if pd.isna(v):
                    continue  # null 跳过判定,不剔除
                if not rule_passes(v, rule["op"], rule["value"]):
                    selected.remove(f)
                    dropped.append({"feature": f,
                                    "reason": f"gain_ratio={v} 不满足 {rule['op']} {rule['value']}"})
    results = {"selected": selected, "dropped": dropped, "user_confirmed": False}
    return results, {"selected": len(selected), "dropped": len(dropped)}


if __name__ == "__main__":
    cli_main("final_var_select", TOOL, final_var_select,
             param_keys=["screen_rules", "screen_options.drop_low_importance", "corr.cluster_representative"])