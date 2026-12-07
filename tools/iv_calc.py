# -*- coding: utf-8 -*-
# tools/iv_calc.py — IV衰减率统计(iv_decay_stats),口径见 AGENT/stats_agent.md「步骤详细口径」
# 划分映射(已裁决):split==base_data → train+test(基准),split==test_data → oot
# 边界仅在基准群体非空样本上定:等频 iv_init_bins → 卡方合并 ≤ iv_max_bins;同一边界套三口径
# 统计类步骤只计算统计量并落库,不产出 kept/reason;失败信封落 errors/
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import BusinessError, InvalidDataError, cli_main
from common.binning import MISSING, apply_bins, chi_merge, equal_freq_bins
from common.metrics import woe_iv
from common.stats_io import feature_file_map, load_wide

TOOL = "tools/iv_calc.py"


def _group_iv(x, y, edges):
    """同一套边界套给定群体:逐箱计数(含 missing 箱,始终呈现)→ WOE/IV。
    返回 (iv 合计, bins 明细行);明细末箱右闭(含最大值)"""
    codes = apply_bins(x, edges)
    yy = np.asarray(y, dtype=float)
    k = max(len(edges) - 1, 0)
    groups = [(i, codes == i) for i in range(k)] + [("missing", codes == MISSING)]
    bad = np.array([int((yy[m] == 1).sum()) for _, m in groups])
    good = np.array([int((yy[m] == 0).sum()) for _, m in groups])
    woe, iv_part, iv = woe_iv(bad, good)
    rows = []
    for j, (label, m) in enumerate(groups):
        if label == "missing":
            bin_id, rng = "missing", "missing"
        else:
            bin_id = label + 1
            bracket = "]" if label == k - 1 else ")"
            rng = f"[{edges[label]:.4f},{edges[label + 1]:.4f}{bracket}"
        rows.append({"bin": bin_id, "range": rng, "total": int(m.sum()),
                     "bad": int(bad[j]), "good": int(good[j]),
                     "woe": float(woe[j]), "iv_part": float(iv_part[j])})
    return iv, rows


def iv_calc(cfg, run_id):
    """三口径 IV 与衰减率;iv_train_test≈0 时衰减率置 null 并预警;bins 明细用基准 train+test 口径"""
    b = cfg.get("binning", {})
    init_bins, max_bins = b.get("iv_init_bins"), b.get("iv_max_bins")
    missing = [k for k, v in [("iv_init_bins", init_bins), ("iv_max_bins", max_bins)] if v is None]
    if missing:
        raise BusinessError(f"缺少分箱参数: {missing}",
                            "补全 config binning.iv_init_bins/iv_max_bins 后重跑本步", code="missing_param")
    if not (isinstance(init_bins, int) and init_bins >= 1 and isinstance(max_bins, int) and max_bins >= 1):
        raise BusinessError("iv_init_bins/iv_max_bins 须为正整数",
                            "修正 config binning 参数后重跑本步", code="invalid_param")
    wide = load_wide(run_id)
    fmap = feature_file_map(run_id)
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    is_base = (wide["split"] == "base_data").to_numpy()  # train+test
    is_oot = (wide["split"] == "test_data").to_numpy()   # oot
    rows, warnings = [], []
    for f, fk in fmap.items():
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑IV衰减率统计(iv_decay_stats)")
        x = wide[f].to_numpy(dtype=float)
        xb, yb = x[is_base], y[is_base]
        edges = chi_merge(xb, yb, equal_freq_bins(xb, init_bins), max_bins) #仅非空样本等频分箱,返回去重后的分位边界数组。 常量列退化为 [v,v] 单箱;全空列返回空数组(无非空箱)
        iv_tt, bins = _group_iv(xb, yb, edges)
        iv_oot, _ = _group_iv(x[is_oot], y[is_oot], edges)
        iv_total, _ = _group_iv(x, y, edges)
        decay = (iv_oot - iv_tt) / iv_tt if iv_tt >= 1e-6 else None
        row = {"file_name": fk, "feature": f, "iv_total": iv_total, "iv_train_test": iv_tt,
               "iv_oot": iv_oot, "iv_decay_rate": decay, "bins": bins}
        if decay is None:
            row["warning"] = "iv_train_test≈0,衰减率置 null"
            warnings.append(f)
        rows.append(row)
    return {"features": rows, "warnings": warnings}, {"features": len(rows), "warnings": len(warnings)}


if __name__ == "__main__":
    cli_main("iv_decay_stats", TOOL, iv_calc,
             param_keys=["binning.iv_init_bins", "binning.iv_max_bins", "data.target_col"])