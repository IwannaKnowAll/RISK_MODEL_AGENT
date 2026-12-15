# -*- coding: utf-8 -*-
# tools/fst_var_select.py — 规则初筛(fst_var_select),口径见 AGENT/screen_agent.md「步骤详细口径」
# 成功路径不新增 artifact:kept/reason 写回宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值
# 裁决(2026-12-03):初筛存活 0 个指标 → business_error(退出码 2),提示调整阈值后重跑,不写回宽表/信封
# --analyze:初筛前置分析(分析 Agent 触发),IV/PSI 分位分箱表落分析文件,供用户定阈值参考,不执行筛选
import argparse
import fnmatch
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import BusinessError, InvalidDataError, print_status, read_latest, write_artifact
from common.rules import rule_passes, validate_rules

STEP = "fst_var_select"
TOOL = "tools/fst_var_select.py"


def fst_var_select(cfg, run_id):
    """逐规则顺序评估仍存活指标;null 跳过+预警,warn 仅标记,exclude 剔除。
    gain_ratio 规则跳过(受 drop_low_importance 开关控制,仅指标终筛执行)。
    kept/reason 写回宽表 csv,瀑布表写回 stat_wide_merge 信封;存活 0 → business_error"""
    validate_rules(cfg)
    env = read_latest(run_id, "stat_wide_merge")
    wide = pd.read_csv(env["results"]["wide_path"])
    n0 = len(wide)
    kept = [True] * n0
    notes = [[] for _ in range(n0)]
    waterfall = []
    for rule in cfg["screen_rules"]:
        stat, op, value, level = rule["stat"], rule["op"], rule["value"], rule["level"]
        if stat == "gain_ratio":
            continue
        cols = [c for c in wide.columns if fnmatch.fnmatchcase(c, stat)]
        if not cols:
            continue  # 只评估宽表已合并统计量对应的规则
        dropped = 0
        for col in cols:
            for i in range(n0):
                if not kept[i]:
                    continue
                v = wide[col].iloc[i]
                label = f"{col} {op} {value}"
                if pd.isna(v):
                    notes[i].append(f"warn:{label} 取值 null,跳过判定")
                    continue
                if rule_passes(v, op, value):
                    continue
                if level == "exclude":
                    kept[i] = False
                    dropped += 1
                    notes[i].append(f"exclude:{label} 不满足({col}={v})")
                else:
                    notes[i].append(f"warn:{label} 不满足({col}={v})")
        remaining = sum(kept)
        waterfall.append({"rule": f"{stat} {op} {value} ({level})",
                          "dropped_count": dropped, "remaining_count": remaining,
                          "cumulative_dropped_ratio": (n0 - remaining) / n0})
    survivors = sum(kept)
    if survivors == 0:
        raise BusinessError(
            f"规则初筛后存活指标为 0(输入 {n0} 个全部被剔除),下游相关性聚簇/预模型重要度无输入",
            "调整 run config 的 screen_rules 阈值(如 iv 类阈值)后重跑本步")
    wide["kept"] = kept
    wide["reason"] = [";".join(n) for n in notes]
    wide.to_csv(env["results"]["wide_path"], index=False)
    env["results"]["waterfall"] = waterfall
    env_path = Path("artifacts") / run_id / f"{run_id}_stat_wide_merge.json"
    env_path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"waterfall": waterfall}, {"input_features": n0, "survivors": survivors}


def fst_analysis(cfg, run_id):
    """初筛前置分析(--analyze,分析 Agent 触发,口径见 AGENT/analysis_agent.md「步骤详细口径」):
    逐 IV/PSI 列剔 null → 升序排序 → 按指标个数均分 n_buckets 箱(不整除时箱间差 ≤1),
    每箱 min/max 取 2 位小数;落分析信封 {run_id}_analysis_fst_var_select.json(user_confirmed=false 等阈值确认)。
    不执行筛选、不写回宽表 kept/reason、不写瀑布表"""
    sa = cfg.get("screen_analysis")
    if not sa:
        raise BusinessError("config 缺少 screen_analysis 键(n_buckets/iv_cols/psi_cols)",
                            "在 run config 补齐 screen_analysis 后重跑前置分析", code="missing_param")
    n_buckets, iv_cols, psi_cols = sa.get("n_buckets"), sa.get("iv_cols"), sa.get("psi_cols")
    if not isinstance(n_buckets, int) or n_buckets < 1 or not iv_cols or not psi_cols:
        raise BusinessError("screen_analysis 非法:n_buckets 须为正整数,iv_cols/psi_cols 须为非空列表",
                            "修正 run config 的 screen_analysis 后重跑前置分析", code="invalid_param")
    env = read_latest(run_id, "stat_wide_merge")
    wide = pd.read_csv(env["results"]["wide_path"])
    missing_cols = [c for c in iv_cols + psi_cols if c not in wide.columns]
    if missing_cols:
        raise InvalidDataError(f"统计宽表缺少分析列:{missing_cols}",
                               "核对上游统计步骤产物与 screen_analysis 配置列名后重跑前置分析")

    def bucket_table(cols):
        table = {}
        for col in cols:
            vals = wide[col].dropna().sort_values().to_numpy(dtype=float)
            groups = np.array_split(vals, n_buckets)  # 按个数均分,不整除时箱间差 ≤1
            rows = []
            for i, g in enumerate(groups):
                lo, hi = i * 100 / n_buckets, (i + 1) * 100 / n_buckets
                bracket = "]" if i == n_buckets - 1 else ")"
                rows.append({"bucket": f"[{lo:g}%,{hi:g}%{bracket}", "count": int(len(g)),
                             "min": round(float(g.min()), 2) if len(g) else None,
                             "max": round(float(g.max()), 2) if len(g) else None})
            table[col] = {"null_count": int(wide[col].isna().sum()), "buckets": rows}
        return table

    results = {"iv_table": bucket_table(iv_cols), "psi_table": bucket_table(psi_cols),
               "user_confirmed": False}
    summary = {"n_features": len(wide), "iv_cols": len(iv_cols), "psi_cols": len(psi_cols),
               "n_buckets": n_buckets}
    write_artifact(run_id, STEP, TOOL, params={"mode": "analyze", "screen_analysis": sa},
                   status="success", results=results, summary=summary,
                   name=f"{run_id}_analysis_{STEP}.json")
    return results, summary


if __name__ == "__main__":
    # 成功路径不新增 artifact,不走 cli_main;失败信封仍落 errors/(协议 5.3),异常映射与 cli_main 一致
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--analyze", action="store_true", help="初筛前置分析:只落分析文件,不执行筛选")
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = ({"mode": "analyze", "screen_analysis": cfg.get("screen_analysis")} if args.analyze
              else {"screen_rules": cfg.get("screen_rules"), "screen_options": cfg.get("screen_options")})
    # 失败信封名与分析路由同源:--analyze 用分析信封名(server._err_step 路由口径)
    err_name = (f"{args.run_id}_analysis_{STEP}.json" if args.analyze
                else f"{args.run_id}_{STEP}.json")
    try:
        results, summary = fst_analysis(cfg, args.run_id) if args.analyze else fst_var_select(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"},
                             out_dir="errors", name=err_name)
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint},
                             out_dir="errors", name=err_name)
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="error",
                             error=err, out_dir="errors", name=err_name)
        print_status(out, "error", {})
        sys.exit(2)
    # 状态行 out:--analyze 指向分析文件;常规指向承载瀑布表的 stat_wide_merge 信封
    out_name = (f"{args.run_id}_analysis_{STEP}.json" if args.analyze
                else f"{args.run_id}_stat_wide_merge.json")
    print_status(str(Path("artifacts") / args.run_id / out_name), "success", summary)