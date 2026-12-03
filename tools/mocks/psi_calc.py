# -*- coding: utf-8 -*-
# tools/mocks/psi_calc.py — MOCK:PSI统计(psi_stats)
# PSI 为按列名语义的确定性假值:score_04 主口径 0.35>0.25 保证被初筛剔除;月度明细按固定公式派生
# 口径见 AGENT/stats_agent.md「步骤详细口径」
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main
from mocks._helpers import feature_file_map, load_wide

TOOL = "tools/mocks/psi_calc.py"


def _base_psi(feature):
    """MOCK 确定性 PSI:按列名语义分档"""
    if feature == "score_04":
        return 0.35  # 超 screen_rules psi_train_test_vs_oot<=0.25,初筛剔除
    if feature.startswith("score_"):
        return 0.05
    if feature.startswith("f0_"):
        return 0.03
    return 0.01


def psi_calc(cfg, run_id):
    """MOCK 四口径 PSI + 月度明细:主口径=base,逐月序列=固定公式,判定取序列最大"""
    wide = load_wide(run_id)
    months = sorted(wide[cfg["data"]["month_col"]].unique().tolist())
    rows = []
    for f, fk in feature_file_map(run_id).items():
        base = _base_psi(f)
        adjacent = [{"month": int(months[i + 1]), "psi": round(base * 0.4 + 0.002 * i, 6)}
                    for i in range(len(months) - 1)]
        vs_first = [{"month": int(m), "psi": round(base * 0.3 + 0.002 * i, 6)}
                    for i, m in enumerate(months[1:])]
        vs_last = [{"month": int(m), "psi": round(base * 0.3 + 0.002 * i, 6)}
                   for i, m in enumerate(months[:-1])]
        rows.append({"file_name": fk, "feature": f,
                     "psi_train_test_vs_oot": base,
                     "psi_adjacent_month_max": max((d["psi"] for d in adjacent), default=0.0),
                     "psi_vs_first_month_max": max((d["psi"] for d in vs_first), default=0.0),
                     "psi_vs_last_month_max": max((d["psi"] for d in vs_last), default=0.0),
                     "monthly_detail": {"adjacent_month": adjacent,
                                        "vs_first_month": vs_first, "vs_last_month": vs_last}})
    return {"features": rows}, {"features": len(rows), "months": len(months)}


if __name__ == "__main__":
    cli_main("psi_stats", TOOL, psi_calc, param_keys=["binning.psi_bins"])