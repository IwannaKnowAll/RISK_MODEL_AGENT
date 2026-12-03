# -*- coding: utf-8 -*-
# tools/missing_single.py — 缺失单一值统计(missing_single_stats),口径见 AGENT/stats_agent.md「步骤详细口径」
# 缺失率=空值数/总样本数;单一值率=非空最高频取值占比;全空列单一值率规定为 1
# 统计类步骤只计算统计量并落库,不产出 kept/reason,不做筛选判定;失败信封落 errors/
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import InvalidDataError, cli_main
from common.stats_io import feature_file_map, load_wide

TOOL = "tools/missing_single.py"


def missing_single(cfg, run_id):
    """逐指标计算缺失率/单一值率,file_name 取自列角色表"""
    wide = load_wide(run_id)
    rows = []
    for f, fk in feature_file_map(run_id).items():
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失", "核对列角色表与宽表连接(data_join)产物后重跑缺失单一值统计(missing_single_stats)")
        s = wide[f]
        nn = s.dropna()
        svr = 1.0 if len(nn) == 0 else float(nn.value_counts(normalize=True).iloc[0])
        rows.append({"file_name": fk, "feature": f,
                     "missing_rate": float(s.isna().mean()), "single_value_rate": svr})
    return {"features": rows}, {"features": len(rows)}


if __name__ == "__main__":
    cli_main("missing_single_stats", TOOL, missing_single)