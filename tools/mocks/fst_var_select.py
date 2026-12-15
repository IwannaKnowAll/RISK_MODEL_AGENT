# -*- coding: utf-8 -*-
# tools/mocks/fst_var_select.py — MOCK:规则初筛(fst_var_select),不新增 artifact(AGENTS.md 2.4)
# kept/reason 写回统计宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值;口径见 AGENT/screen_agent.md
# --analyze:初筛前置分析(分析 Agent 触发),IV/PSI 分位分箱表落分析文件,供用户定阈值参考,不执行筛选
import argparse
import fnmatch
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import BusinessError, InvalidDataError, print_status, read_latest, write_artifact
from common.rules import rule_passes

TOOL = "tools/mocks/fst_var_select.py"


def fst_var_select(cfg, run_id):
    """MOCK 规则初筛:逐规则顺序评估仍存活指标;null 跳过+预警,warn 仅标记,exclude 剔除。
    gain_ratio 规则跳过(受 drop_low_importance 开关控制,仅指标终筛执行)"""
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
    wide["kept"] = kept
    wide["reason"] = [";".join(n) for n in notes]
    wide.to_csv(env["results"]["wide_path"], index=False)
    env["results"]["waterfall"] = waterfall
    env_path = Path("artifacts") / run_id / f"{run_id}_stat_wide_merge.json"
    env_path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"waterfall": waterfall}, {"input_features": n0, "survivors": sum(kept)}


def fst_analysis(cfg, run_id):
    """MOCK 初筛前置分析(--analyze):与真实实现同口径(分箱为确定性计算,mock 直接复用逻辑)。
    逐 IV/PSI 列剔 null → 升序 → 按个数均分 n_buckets 箱,min/max 取 2 位小数;
    落分析信封 {run_id}_analysis_fst_var_select.json(user_confirmed=false),不执行筛选"""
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
    write_artifact(run_id, "fst_var_select", TOOL, params={"mode": "analyze", "screen_analysis": sa},
                   status="success", results=results, summary=summary,
                   name=f"{run_id}_analysis_fst_var_select.json")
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
    err_name = (f"{args.run_id}_analysis_fst_var_select.json" if args.analyze
                else f"{args.run_id}_fst_var_select.json")
    try:
        results, summary = fst_analysis(cfg, args.run_id) if args.analyze else fst_var_select(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"},
                             out_dir="errors", name=err_name)
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint},
                             out_dir="errors", name=err_name)
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="error",
                             error=err, out_dir="errors", name=err_name)
        print_status(out, "error", {})
        sys.exit(2)
    # 状态行 out:--analyze 指向分析文件;常规指向承载瀑布表的 stat_wide_merge 信封
    out_name = (f"{args.run_id}_analysis_fst_var_select.json" if args.analyze
                else f"{args.run_id}_stat_wide_merge.json")
    print_status(str(Path("artifacts") / args.run_id / out_name), "success", summary)