# -*- coding: utf-8 -*-
# tools/mocks/iv_calc.py — MOCK:IV衰减率统计(iv_decay_stats)
# IV 为按列名语义的确定性假值:noise_* 低于初筛阈值 0.02 保证被剔除;分箱边界取宽表真实分位点
# 三口径固定比例:iv_total=base、iv_train_test=0.95*base、iv_oot=0.90*base;口径见 AGENT/stats_agent.md
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import cli_main
from mocks._helpers import feature_file_map, load_wide

TOOL = "tools/mocks/iv_calc.py"


def _base_iv(feature):
    """MOCK 确定性 IV:按列名语义分档"""
    if feature == "f0_01":
        return 0.60
    if feature.startswith("f0_"):
        return 0.20
    if feature.startswith("score_"):
        return 0.12
    return 0.005  # noise_* 等:低于 screen_rules iv_total>=0.02,初筛剔除


def _bins(s, iv_total, k, bad_rate):
    """MOCK 分箱表:边界取非空分位点,k 个非空箱 + missing 箱;iv_part 按降序权重分摊 iv_total"""
    nn = s.dropna()
    edges = np.unique(nn.quantile(np.linspace(0, 1, k + 1)).to_numpy()) if len(nn) else np.array([0.0, 1.0])
    n_nonnull, n_missing = len(nn), int(s.isna().sum())
    weights = list(range(len(edges), 0, -1))  # 非空箱 k 个 + missing 箱,权重降序
    wsum = sum(weights)
    rows = []
    for i in range(len(edges) - 1):
        total = n_nonnull // max(len(edges) - 1, 1)
        bad = int(total * bad_rate)
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "good": total - bad,
                     "woe": 0.5 if i % 2 == 0 else -0.5,
                     "iv_part": iv_total * weights[i] / wsum})
    bad = int(n_missing * bad_rate)
    rows.append({"bin": "missing", "range": "missing", "total": n_missing,
                 "bad": bad, "good": n_missing - bad, "woe": 0.1,
                 "iv_part": iv_total * weights[-1] / wsum})
    return rows


def iv_calc(cfg, run_id):
    """MOCK IV 三口径与衰减率;iv_train_test≈0 时衰减率置 null 并预警"""
    wide = load_wide(run_id)
    k = cfg.get("binning", {}).get("iv_max_bins", 6)
    bad_rate = float(wide[cfg["data"]["target_col"]].mean())
    rows, warnings = [], []
    for f, fk in feature_file_map(run_id).items():
        base = _base_iv(f)
        iv_tt, iv_oot = base * 0.95, base * 0.90
        decay = (iv_oot - iv_tt) / iv_tt if iv_tt >= 1e-6 else None
        row = {"file_name": fk, "feature": f, "iv_total": base,
               "iv_train_test": iv_tt, "iv_oot": iv_oot, "iv_decay_rate": decay,
               "bins": _bins(wide[f], base, k, bad_rate)}
        if decay is None:
            row["warning"] = "iv_train_test≈0,衰减率置 null"
            warnings.append(f)
        rows.append(row)
    return {"features": rows, "warnings": warnings}, {"features": len(rows), "warnings": len(warnings)}


if __name__ == "__main__":
    cli_main("iv_decay_stats", TOOL, iv_calc,
             param_keys=["binning.iv_init_bins", "binning.iv_max_bins"])