# -*- coding: utf-8 -*-
# tools/final_var_select.py — 指标终筛(final_var_select),口径见 AGENT/screen_agent.md「步骤详细口径」
# 读 stat_wide_complete 后的完整统计宽表:簇内代表 + 可选 gain_ratio 剔除 + 用户手工剔除;产出保留/剔除全清单
# 决策门前置(镜像初筛):--analyze 产 feature_stats+簇代表对比+重要度分布分析文件,用户确认写回 analysis 信封后才执行本步
# 裁决(2026-12-04):终筛 selected==0 正常落库空清单,交决策点裁决
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import (BusinessError, InvalidDataError, _extract_params,
                             print_status, write_artifact)
from common.rules import rule_passes, validate_rules
from common.stats_io import load_stat_wide

STEP = "final_var_select"
TOOL = "tools/final_var_select.py"
_REP_ENUM = ("iv", "importance")
_COMPLETE_COLS = ("cluster_id", "gain", "gain_ratio", "rank")
_PARAM_KEYS = ["screen_rules", "screen_options", "corr.cluster_representative"]


def _options(cfg):
    """corr.cluster_representative / screen_options.drop_low_importance / manual_drop 校验(缺参引导),
    默认值 iv/false/[] 为 screen_agent.md 明示默认"""
    rep = cfg.get("corr", {}).get("cluster_representative", "iv")
    if rep not in _REP_ENUM:
        raise BusinessError(f"cluster_representative 非法:{rep!r},须属 {_REP_ENUM}",
                            "修正 run config 的 corr.cluster_representative 后重跑本步", code="invalid_param")
    drop = cfg.get("screen_options", {}).get("drop_low_importance", False)
    if not isinstance(drop, bool):
        raise BusinessError(f"drop_low_importance 非法:{drop!r},须为布尔值",
                            "修正 run config 的 screen_options.drop_low_importance 后重跑本步", code="invalid_param")
    manual = cfg.get("screen_options", {}).get("manual_drop", [])
    if not isinstance(manual, list) or any(not isinstance(f, str) or not f for f in manual):
        raise BusinessError(f"manual_drop 非法:{manual!r},须为指标名字符串列表",
                            "修正 run config 的 screen_options.manual_drop 后重跑本步", code="invalid_param")
    return rep, drop, manual


def _load_complete_wide(run_id):
    """读补齐后的完整统计宽表:kept 列(初筛已跑)+ 补齐列(补齐已跑)双重校验"""
    wide = load_stat_wide(run_id)
    if "kept" not in wide.columns:
        raise InvalidDataError("统计宽表缺少 kept 列,规则初筛尚未执行",
                               "先执行规则初筛(fst_var_select,tools/fst_var_select.py)后再重跑本步")
    missing = [c for c in _COMPLETE_COLS if c not in wide.columns]
    if missing:
        raise InvalidDataError(f"统计宽表缺少补齐列 {missing},统计量宽表补齐尚未执行",
                               "先执行统计量宽表补齐(stat_wide_complete,tools/stat_merge.py --phase complete)后再重跑本步")
    return wide


def final_var_select(cfg, run_id):
    """完整统计宽表终筛:初筛剔除沿用 reason;存活指标簇内按 rep_stat 降序取代表,其余去重剔除;
    drop_low_importance=true 时执行 gain_ratio exclude 规则(null 跳过);
    manual_drop(前置分析确认卡写回)移出 selected,reason=用户手工剔除;selected==0 正常落库交决策点"""
    validate_rules(cfg)
    rep, drop_low, manual = _options(cfg)
    wide = _load_complete_wide(run_id)
    dropped = [{"feature": r.feature, "reason": r.reason or "初筛剔除"}
               for r in wide[wide["kept"] != True].itertuples()]
    alive = wide[wide["kept"] == True].copy()
    rep_stat = "iv_total" if rep == "iv" else "gain"
    selected = []
    for _, grp in alive.groupby("cluster_id"):
        grp = grp.sort_values(rep_stat, ascending=False, kind="stable")
        selected.append(grp.iloc[0]["feature"])
        for r in grp.iloc[1:].itertuples():
            dropped.append({"feature": r.feature,
                            "reason": f"簇内去重: 保留 {grp.iloc[0]['feature']}({rep_stat}={getattr(grp.iloc[0], rep_stat)})"})
    if drop_low:
        for rule in cfg["screen_rules"]:
            if rule["stat"] != "gain_ratio" or rule["level"] != "exclude":
                continue
            for f in list(selected):
                v = float(wide.loc[wide["feature"] == f, "gain_ratio"].iloc[0])
                if pd.isna(v):
                    continue  # null 跳过判定
                if not rule_passes(v, rule["op"], rule["value"]):
                    selected.remove(f)
                    dropped.append({"feature": f, "reason": f"低重要度剔除: gain_ratio={v} 不满足 {rule['op']} {rule['value']}"})
    for f in manual:
        if f in selected:  # 已被簇内去重/低重要度剔除的指标不重复落 dropped
            selected.remove(f)
            dropped.append({"feature": f, "reason": "用户手工剔除"})
    results = {"selected": selected, "dropped": dropped, "user_confirmed": False}
    return results, {"selected": len(selected), "dropped": len(dropped)}


def final_analysis(cfg, run_id, tool=TOOL):
    """终筛前置分析(--analyze,分析 Agent 触发,口径见 AGENT/analysis_agent.md「步骤详细口径」):
    初筛存活指标(kept==True)产三块参考数据,落分析信封 {run_id}_analysis_final_var_select.json
    (llm_advice=null/user_confirmed=false);不执行筛选;llm_advice 由分析 Agent 调 LLM 写回(AGENTS 3.1 例外三):
    - feature_stats:逐行抽取 config screen_analysis.final_cols 统计量列
    - cluster_compare:逐簇成员 iv/gain/gain_ratio + iv 代表/importance 代表标记
      (代表口径镜像执行:对应统计量降序稳定排序取首现)
    - importance_dist:gain_ratio 分位表(screen_analysis.quantiles)+
      topN 累计 gain 占比表(N=screen_analysis.gain_top_n,默认 10)"""
    sa = cfg.get("screen_analysis")
    cols = sa.get("final_cols") if isinstance(sa, dict) else None
    if not cols:
        raise BusinessError("config 缺少 screen_analysis.final_cols(终筛前置分析统计量列清单)",
                            "在 run config 补齐 screen_analysis.final_cols 后重跑前置分析", code="missing_param")
    if not isinstance(cols, list) or any(not isinstance(c, str) or not c for c in cols):
        raise BusinessError(f"final_cols 非法:{cols!r},须为列名字符串非空列表",
                            "修正 run config 的 screen_analysis.final_cols 后重跑前置分析", code="invalid_param")
    quantiles = sa.get("quantiles")
    if (not isinstance(quantiles, list) or not quantiles
            or any(isinstance(q, bool) or not isinstance(q, (int, float)) or not 0 < q < 1 for q in quantiles)
            or any(b <= a for a, b in zip(quantiles, quantiles[1:]))):
        raise BusinessError(f"screen_analysis.quantiles 非法:{quantiles!r},须为(0,1)内严格升序数值列表",
                            "修正 run config 的 screen_analysis.quantiles 后重跑前置分析", code="invalid_param")
    top_n = sa.get("gain_top_n", 10)
    if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n <= 0:
        raise BusinessError(f"screen_analysis.gain_top_n 非法:{top_n!r},须为正整数",
                            "修正 run config 的 screen_analysis.gain_top_n 后重跑前置分析", code="invalid_param")
    wide = _load_complete_wide(run_id)
    missing = [c for c in cols if c not in wide.columns]
    if missing:
        raise InvalidDataError(f"统计宽表缺少分析列:{missing}",
                               "核对上游统计步骤产物与 screen_analysis.final_cols 配置列名后重跑前置分析")
    alive = wide[wide["kept"] == True]
    # to_json 统一 numpy 类型与 NaN→null,保证信封 JSON 合法
    rows = json.loads(alive[cols].to_json(orient="records"))
    cluster_compare = []
    for cid, grp in alive.groupby("cluster_id"):
        iv_rep = grp.sort_values("iv_total", ascending=False, kind="stable").iloc[0]["feature"]
        imp_rep = grp.sort_values("gain", ascending=False, kind="stable").iloc[0]["feature"]
        for row in json.loads(grp[["feature", "iv_total", "gain", "gain_ratio"]].to_json(orient="records")):
            cluster_compare.append({"cluster_id": float(cid), **row,
                                    "is_iv_rep": row["feature"] == iv_rep,
                                    "is_imp_rep": row["feature"] == imp_rep})
    vals = alive["gain_ratio"].dropna()
    quantile_rows = [{"quantile": q,
                      "value": round(float(np.quantile(vals, q)), 6) if len(vals) else None}
                     for q in quantiles]
    total_gain = float(alive["gain"].dropna().sum())
    top_rows, cum = [], 0.0
    top = alive.sort_values("gain", ascending=False, kind="stable").head(top_n)
    for i, row in enumerate(json.loads(top[["feature", "gain", "gain_ratio"]].to_json(orient="records")), start=1):
        share = None
        if row["gain"] is not None and total_gain > 0:
            cum += row["gain"]
            share = round(cum / total_gain, 6)
        top_rows.append({"rank": i, **row, "cum_gain_share": share})
    results = {"feature_stats": rows, "cluster_compare": cluster_compare,
               "importance_dist": {"gain_ratio_quantiles": quantile_rows, "top_gain": top_rows},
               "llm_advice": None, "user_confirmed": False}
    summary = {"n_features": len(rows), "n_cols": len(cols)}
    write_artifact(run_id, STEP, tool, params={"mode": "analyze", "screen_analysis.final_cols": cols},
                   status="success", results=results, summary=summary,
                   name=f"{run_id}_analysis_{STEP}.json")
    return results, summary


if __name__ == "__main__":
    # --analyze 自写分析信封,常规落默认名,不走 cli_main;异常映射与 cli_main 一致(协议 5.3)
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--analyze", action="store_true", help="终筛前置分析:只落分析文件,不执行筛选")
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = ({"mode": "analyze", "screen_analysis.final_cols": (cfg.get("screen_analysis") or {}).get("final_cols")}
              if args.analyze else _extract_params(cfg, _PARAM_KEYS))
    # 信封名成功/失败同源:--analyze 用分析信封名(server._err_step 路由口径)
    out_name = (f"{args.run_id}_analysis_{STEP}.json" if args.analyze
                else f"{args.run_id}_{STEP}.json")
    try:
        results, summary = final_analysis(cfg, args.run_id) if args.analyze else final_var_select(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"},
                             out_dir="errors", name=out_name)
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint},
                             out_dir="errors", name=out_name)
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="error",
                             error=err, out_dir="errors", name=out_name)
        print_status(out, "error", {})
        sys.exit(2)
    # 状态行 out:--analyze 指向分析文件;常规指向本步默认信封
    if not args.analyze:
        write_artifact(args.run_id, STEP, TOOL, params=params, status="success",
                       results=results, summary=summary)
    print_status(str(Path("artifacts") / args.run_id / out_name), "success", summary)