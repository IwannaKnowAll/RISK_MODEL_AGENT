# -*- coding: utf-8 -*-
# tools/mocks/missing_single.py — MOCK:缺失单一值统计(missing_single_stats)
# 缺失率/单一值率从宽表实算(简单占比,非假值);口径见 AGENT/stats_agent.md「步骤详细口径」
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main
from mocks._helpers import feature_file_map, load_wide

TOOL = "tools/mocks/missing_single.py"


def missing_single(cfg, run_id):
    """MOCK 缺失单一值:缺失率=空值数/总样本数;单一值率=非空最高频取值占比;全空列规定为 1"""
    wide = load_wide(run_id)
    rows = []
    for f, fk in feature_file_map(run_id).items():
        s = wide[f]
        nn = s.dropna()
        svr = 1.0 if len(nn) == 0 else float(nn.value_counts(normalize=True).iloc[0])
        rows.append({"file_name": fk, "feature": f,
                     "missing_rate": float(s.isna().mean()), "single_value_rate": svr})
    return {"features": rows}, {"features": len(rows)}


if __name__ == "__main__":
    cli_main("missing_single_stats", TOOL, missing_single)