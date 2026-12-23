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


def missing_single(cfg, run_id): # 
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

"""
Q: cfg里包含文件路径吗？def missing_single(cfg, run_id)如何知道他该分析哪个文件？
A: Melody，结论： 不靠 cfg 找文件，靠 run_id 检索上游信封 。cfg 里虽可能有原始数据路径（供 data_peek 用），但`missing_single` 函数体里根本没用 cfg——本步无阈值参数，cfg 只是 CLI 统一入参形式。
文件定位链路：
1. cli_main 解析`--config/--run-id` ，把 cfg 和 run_id 传给函数
2. load_wide(run_id) → read_latest 按英文名精确读`runs/{run_id}/artifacts/{run_id}_data_join.json` ，取信封里`results.wide_path` ，加载宽表 csv（即`runs/{run_id}/data/{run_id}_joined.csv` ）
3. feature_file_map(run_id) 读`runs/{run_id}/artifacts/{run_id}_column_role_infer.json` ，取 role=feature 的`{new_name: file_key}` ，决定分析哪些列、每列属于哪个源文件
即协议 4.2：工具按上游步骤英文名检索 artifact 作输入，路径由上游信封登记，run_id 是唯一的定位钥匙。上游信封缺失或非 success 时 read_latest 抛 BusinessError（退出码 2），提示先跑上游。
"""
if __name__ == "__main__":
    cli_main("missing_single_stats", TOOL, missing_single)