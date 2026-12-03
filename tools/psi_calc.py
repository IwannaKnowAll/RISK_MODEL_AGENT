# -*- coding: utf-8 -*-
# tools/psi_calc.py — PSI统计(psi_stats),口径见 AGENT/stats_agent.md「步骤详细口径」
# 划分映射(已裁决):split==base_data → train+test(基准),split==test_data → oot
# 逐对比较独立切分:每对以基准(expected)群体非空样本等频 psi_bins 定边界套两群体;空值独立 missing 箱
# 边界裁决(2026-12-03):单月数据三个月度 max=0.0;oot 空集 → psi_train_test_vs_oot=null + warning
# 统计类步骤只计算统计量并落库,不产出 kept/reason;失败信封落 errors/
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np

from common.artifact import BusinessError, InvalidDataError, cli_main
from common.binning import MISSING, apply_bins, equal_freq_bins
from common.metrics import psi
from common.stats_io import feature_file_map, load_wide

TOOL = "tools/psi_calc.py"


def _pair_psi(xe, xa, n_bins):
    """单对比较:基准群体非空样本等频 n_bins 定边界,同一边界套两群体;
    逐箱计数(含 missing 箱)→ PSI(占比 floor 1e-6 由 metrics.psi 内部处理)"""
    edges = equal_freq_bins(xe, n_bins)
    ce, ca = apply_bins(xe, edges), apply_bins(xa, edges)
    groups = list(range(max(len(edges) - 1, 0))) + [MISSING]
    e = [int((ce == g).sum()) for g in groups]
    a = [int((ca == g).sum()) for g in groups]
    return psi(e, a)


def psi_calc(cfg, run_id):
    """四口径 PSI + 月度明细;oot 空集主口径置 null 并预警;单月数据月度序列为空、max=0.0"""
    n_bins = cfg.get("binning", {}).get("psi_bins")
    if n_bins is None:
        raise BusinessError("缺少分箱参数: ['psi_bins']",
                            "补全 config binning.psi_bins 后重跑本步", code="missing_param")
    if not (isinstance(n_bins, int) and n_bins >= 1):
        raise BusinessError("psi_bins 须为正整数",
                            "修正 config binning.psi_bins 后重跑本步", code="invalid_param")
    wide = load_wide(run_id)
    fmap = feature_file_map(run_id)
    months = sorted(wide[cfg["data"]["month_col"]].unique().tolist())
    is_base = (wide["split"] == "base_data").to_numpy()  # train+test
    is_oot = (wide["split"] == "test_data").to_numpy()   # oot
    month_vals = wide[cfg["data"]["month_col"]].to_numpy()
    masks = {m: month_vals == m for m in months}
    rows, warnings = [], []
    for f, fk in fmap.items():
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑PSI统计(psi_stats)")
        x = wide[f].to_numpy(dtype=float)
        main = _pair_psi(x[is_base], x[is_oot], n_bins) if is_oot.any() else None
        adjacent = [{"month": int(months[i + 1]),
                     "psi": _pair_psi(x[masks[months[i]]], x[masks[months[i + 1]]], n_bins)}
                    for i in range(len(months) - 1)]
        vs_first = [{"month": int(m), "psi": _pair_psi(x[masks[months[0]]], x[masks[m]], n_bins)}
                    for m in months[1:]]
        vs_last = [{"month": int(m), "psi": _pair_psi(x[masks[months[-1]]], x[masks[m]], n_bins)}
                   for m in months[:-1]]
        row = {"file_name": fk, "feature": f,
               "psi_train_test_vs_oot": main,
               "psi_adjacent_month_max": max((d["psi"] for d in adjacent), default=0.0),
               "psi_vs_first_month_max": max((d["psi"] for d in vs_first), default=0.0),
               "psi_vs_last_month_max": max((d["psi"] for d in vs_last), default=0.0),
               "monthly_detail": {"adjacent_month": adjacent,
                                  "vs_first_month": vs_first, "vs_last_month": vs_last}}
        if main is None:
            row["warning"] = "oot 为空集,psi_train_test_vs_oot 置 null"
            warnings.append(f)
        rows.append(row)
    return {"features": rows, "warnings": warnings}, \
        {"features": len(rows), "months": len(months), "warnings": len(warnings)}


if __name__ == "__main__":
    cli_main("psi_stats", TOOL, psi_calc, param_keys=["binning.psi_bins", "data.month_col"])