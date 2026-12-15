# -*- coding: utf-8 -*-
# tools/fst_var_select.py — 规则初筛(fst_var_select),口径见 AGENT/screen_agent.md「步骤详细口径」
# 成功路径不新增 artifact:kept/reason 写回宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值
# 裁决(2026-12-03):初筛存活 0 个指标 → business_error(退出码 2),提示调整阈值后重跑,不写回宽表/信封
# --analyze:初筛前置分析(分析 Agent 触发),分位总览/阈值敏感性/方案对比三表落分析文件,供用户定阈值参考,不执行筛选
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


# 三预设中文名(展示用;键名以 config screen_analysis.preset_targets 为准)
PRESET_CN = {"loose": "宽松", "balanced": "均衡", "strict": "严格"}


def _q(vals, q):
    """分位点(线性插值),6 位小数;vals 须已剔 null"""
    return round(float(np.quantile(vals, q)), 6)


def _kept_mask(wide, rules):
    """全规则判定存活布尔列表(与 fst_var_select 判定语义一致,但不写回宽表/信封):
    gain_ratio 跳过、通配展开、null 跳过、warn 仅标记、exclude 剔除"""
    n0 = len(wide)
    kept = [True] * n0
    for rule in rules:
        stat, op, value, level = rule["stat"], rule["op"], rule["value"], rule["level"]
        if stat == "gain_ratio":
            continue
        cols = [c for c in wide.columns if fnmatch.fnmatchcase(c, stat)]
        for col in cols:
            for i in range(n0):
                if not kept[i]:
                    continue
                v = wide[col].iloc[i]
                if pd.isna(v) or rule_passes(v, op, value):
                    continue
                if level == "exclude":
                    kept[i] = False
    return kept


def fst_analysis(cfg, run_id, tool=TOOL):
    """初筛前置分析(--analyze,分析 Agent 触发,口径见 AGENT/analysis_agent.md「步骤详细口径」):
    产三张决策参考表(数值全由本函数计算),落分析信封 {run_id}_analysis_fst_var_select.json:
    - quantile_overview:规则涉及统计量(通配展开、去重、宽表存在者)× count/null_count/分位点
    - sensitivity:仅 exclude 级统计量 × 分位候选阈值,其余规则保持 config 现值 → 全规则存活数
    - presets:统一 q 档扫描(方向感知:>= 取 q 分位,<= 取 1-q 分位),按 preset_targets
      目标存活比例取最接近档(平手取更宽松档),报剩余指标数/中位数 IV(iv_total)
    user_confirmed=false 等阈值确认;不执行筛选、不写回宽表 kept/reason、不写瀑布表"""
    validate_rules(cfg)
    sa = cfg.get("screen_analysis")
    if sa is None:
        raise BusinessError("缺少 screen_analysis 参数",
                            "在 run config 补全 screen_analysis(quantiles/preset_targets)后重跑前置分析",
                            code="missing_param")
    if not isinstance(sa, dict):
        raise BusinessError("screen_analysis 须为对象",
                            "修正 run config 的 screen_analysis 为对象后重跑前置分析", code="invalid_param")
    quantiles, targets = sa.get("quantiles"), sa.get("preset_targets")
    if (not isinstance(quantiles, list) or not quantiles
            or not all(isinstance(q, (int, float)) and not isinstance(q, bool) and 0 < q < 1 for q in quantiles)
            or quantiles != sorted(quantiles)):
        raise BusinessError("screen_analysis.quantiles 须为升序且均在 (0,1) 的非空数值列表",
                            "修正 run config 的 screen_analysis.quantiles 后重跑前置分析", code="invalid_param")
    if (not isinstance(targets, dict) or not targets
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1 for v in targets.values())):
        raise BusinessError("screen_analysis.preset_targets 须为非空字典且目标比例均在 (0,1)",
                            "修正 run config 的 screen_analysis.preset_targets 后重跑前置分析", code="invalid_param")
    env = read_latest(run_id, "stat_wide_merge")
    wide = pd.read_csv(env["results"]["wide_path"])

    # 规则涉及统计量:通配展开、保序去重、仅留宽表存在列(与执行期跳过语义一致)
    meta_cols = ("file_name", "feature", "kept", "reason")
    stat_cols, exclude_stats = [], []
    for rule in cfg["screen_rules"]:
        for c in wide.columns:
            if not fnmatch.fnmatchcase(c, rule["stat"]) or c in meta_cols:
                continue
            if c not in stat_cols:
                stat_cols.append(c)
            if rule["level"] == "exclude" and c not in exclude_stats:
                exclude_stats.append(c)

    # 表一:分位总览
    overview = []
    for c in stat_cols:
        vals = wide[c].dropna().to_numpy(dtype=float)
        row = {"stat": c, "count": int(len(vals)), "null_count": int(wide[c].isna().sum())}
        for q in quantiles:
            row[f"P{int(round(q * 100))}"] = _q(vals, q) if len(vals) else None
        overview.append(row)

    # 表二:阈值敏感性(单统计量阈值替换,其余规则保持 config 现值)
    sensitivity = []
    for c in exclude_stats:
        vals = wide[c].dropna().to_numpy(dtype=float)
        op = next(r["op"] for r in cfg["screen_rules"] if r["level"] == "exclude"
                  and fnmatch.fnmatchcase(c, r["stat"]))
        candidates = []
        for q in quantiles:
            if not len(vals):
                continue
            t = _q(vals, q)
            mod = [dict(r, value=t) if r["level"] == "exclude" and fnmatch.fnmatchcase(c, r["stat"])
                   else r for r in cfg["screen_rules"]]
            candidates.append({"quantile": q, "threshold": t,
                               "survivors": int(sum(_kept_mask(wide, mod)))})
        sensitivity.append({"stat": c, "op": op, "candidates": candidates})

    # 表三:统一 q 档扫描 → 三预设按目标存活比例取最接近档
    n0 = int(len(wide))
    scan = []
    for q in quantiles:
        mod = []
        for r in cfg["screen_rules"]:
            cols = [c for c in wide.columns if fnmatch.fnmatchcase(c, r["stat"]) and c not in meta_cols]
            if r["level"] == "exclude" and cols and r["stat"] != "gain_ratio":
                vals = wide[cols[0]].dropna().to_numpy(dtype=float)
                lvl = q if r["op"] in (">=", ">") else 1 - q
                mod.append(dict(r, value=_q(vals, lvl) if len(vals) else r["value"]))
            else:
                mod.append(r)
        kept = _kept_mask(wide, mod)
        iv = wide.loc[kept, "iv_total"].dropna() if "iv_total" in wide.columns else pd.Series(dtype=float)
        scan.append({"q": q, "survivors": int(sum(kept)),
                     "median_iv": round(float(iv.median()), 6) if len(iv) else None, "rules": mod})
    presets = []
    for name, ratio in targets.items():
        best = min(scan, key=lambda sc: (abs(sc["survivors"] - ratio * n0), sc["q"]))
        presets.append({"preset": name, "preset_cn": PRESET_CN.get(name, name),
                        "target_ratio": ratio, "quantile_level": best["q"],
                        "survivors": best["survivors"], "median_iv": best["median_iv"],
                        "rules": best["rules"]})

    results = {"quantile_overview": overview, "sensitivity": sensitivity, "presets": presets,
               "user_confirmed": False}
    summary = {"n_features": n0, "n_stats": len(overview), "n_presets": len(presets)}
    write_artifact(run_id, STEP, tool, params={"mode": "analyze", "screen_analysis": sa},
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