# -*- coding: utf-8 -*-
# tools/mocks/final_var_select.py — MOCK:指标终筛(final_var_select),口径见 AGENT/screen_agent.md
# 簇内代表按 corr.cluster_representative(默认 iv 保留簇内 iv_total 最高,可配 importance)
# drop_low_importance=true 时执行 gain_ratio 规则剔除;manual_drop 用户手工剔除(前置分析确认卡写回)
# --analyze:终筛前置分析(分析 Agent 触发),存活指标统计量抽列落分析文件;
# llm_advice 为确定性占位(MOCK 不调 LLM),信封 schema 与真实实现一致
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import (BusinessError, InvalidDataError, _extract_params,
                             print_status, write_artifact)
from common.rules import rule_passes
from mocks._helpers import load_stat_wide

STEP = "final_var_select"
TOOL = "tools/mocks/final_var_select.py"
_COMPLETE_COLS = ("cluster_id", "gain", "gain_ratio", "rank")
_PARAM_KEYS = ["screen_rules", "screen_options", "corr.cluster_representative"]


def _manual_drop(cfg):
    """manual_drop 校验:指标名字符串列表,默认 []"""
    manual = cfg.get("screen_options", {}).get("manual_drop", [])
    if not isinstance(manual, list) or any(not isinstance(f, str) or not f for f in manual):
        raise BusinessError(f"manual_drop 非法:{manual!r},须为指标名字符串列表",
                            "修正 run config 的 screen_options.manual_drop 后重跑本步", code="invalid_param")
    return manual


def final_var_select(cfg, run_id):
    """MOCK 终筛:初筛剔除清单沿用宽表 reason;存活指标簇内去重;可选 gain_ratio 剔除;
    manual_drop 移出 selected,reason=用户手工剔除。输出保留/剔除全清单与逐条理由"""
    manual = _manual_drop(cfg)
    wide = load_stat_wide(run_id)
    alive = wide[wide["kept"].astype(str) == "True"].copy()
    dropped = [{"feature": r.feature, "reason": r.reason or "初筛剔除"}
               for r in wide[wide["kept"].astype(str) != "True"].itertuples()]
    rep_mode = cfg.get("corr", {}).get("cluster_representative", "iv")
    rep_stat = "gain" if rep_mode == "importance" else "iv_total"
    selected = []
    for cid, grp in alive.groupby("cluster_id"):
        grp = grp.sort_values(rep_stat, ascending=False, kind="stable")  # 并列取宽表首现,确定性
        rep = grp.iloc[0]
        selected.append(rep["feature"])
        for r in grp.iloc[1:].itertuples():
            dropped.append({"feature": r.feature,
                            "reason": f"簇{int(cid)}代表为{rep['feature']}({rep_stat}={rep[rep_stat]}),簇内去重"})
    if cfg.get("screen_options", {}).get("drop_low_importance", False):
        rowmap = alive.set_index("feature")
        for rule in cfg["screen_rules"]:
            if rule["stat"] != "gain_ratio" or rule["level"] != "exclude":
                continue
            for f in list(selected):
                v = rowmap.loc[f, "gain_ratio"]
                if pd.isna(v):
                    continue  # null 跳过判定,不剔除
                if not rule_passes(v, rule["op"], rule["value"]):
                    selected.remove(f)
                    dropped.append({"feature": f,
                                    "reason": f"gain_ratio={v} 不满足 {rule['op']} {rule['value']}"})
    for f in manual:
        if f in selected:  # 已被簇内去重/低重要度剔除的指标不重复落 dropped
            selected.remove(f)
            dropped.append({"feature": f, "reason": "用户手工剔除"})
    results = {"selected": selected, "dropped": dropped, "user_confirmed": False}
    return results, {"selected": len(selected), "dropped": len(dropped)}


def final_analysis(cfg, run_id):
    """MOCK 终筛前置分析(--analyze):与真实实现同口径(抽列为确定性计算,mock 直接复用逻辑)。
    初筛存活指标逐行抽 screen_analysis.final_cols 列,落分析信封
    {run_id}_analysis_final_var_select.json;llm_advice 确定性占位(建议剔除宽表末位存活指标)"""
    sa = cfg.get("screen_analysis")
    cols = sa.get("final_cols") if isinstance(sa, dict) else None
    if not cols:
        raise BusinessError("config 缺少 screen_analysis.final_cols(终筛前置分析统计量列清单)",
                            "在 run config 补齐 screen_analysis.final_cols 后重跑前置分析", code="missing_param")
    if not isinstance(cols, list) or any(not isinstance(c, str) or not c for c in cols):
        raise BusinessError(f"final_cols 非法:{cols!r},须为列名字符串非空列表",
                            "修正 run config 的 screen_analysis.final_cols 后重跑前置分析", code="invalid_param")
    wide = load_stat_wide(run_id)
    if "kept" not in wide.columns:
        raise InvalidDataError("统计宽表缺少 kept 列,规则初筛尚未执行",
                               "先执行规则初筛(fst_var_select,tools/fst_var_select.py)后再重跑本步")
    missing = [c for c in _COMPLETE_COLS if c not in wide.columns]
    if missing:
        raise InvalidDataError(f"统计宽表缺少补齐列 {missing},统计量宽表补齐尚未执行",
                               "先执行统计量宽表补齐(stat_wide_complete,tools/stat_merge.py --phase complete)后再重跑本步")
    missing = [c for c in cols if c not in wide.columns]
    if missing:
        raise InvalidDataError(f"统计宽表缺少分析列:{missing}",
                               "核对上游统计步骤产物与 screen_analysis.final_cols 配置列名后重跑前置分析")
    alive = wide[wide["kept"].astype(str) == "True"]
    rows = json.loads(alive[cols].to_json(orient="records"))
    suggested = [rows[-1]["feature"]] if rows else []
    advice = {"text": (f"MOCK:确定性终筛建议占位,建议剔除 {suggested[0]},明细见 feature_stats"
                       if suggested else "MOCK:确定性终筛建议占位,无存活指标"),
              "suggested_drop": suggested, "note": "仅参考建议，不构成决策"}
    results = {"feature_stats": rows, "llm_advice": advice, "user_confirmed": False}
    summary = {"n_features": len(rows), "n_cols": len(cols)}
    write_artifact(run_id, STEP, TOOL, params={"mode": "analyze", "screen_analysis.final_cols": cols},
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
    if not args.analyze:
        write_artifact(args.run_id, STEP, TOOL, params=params, status="success",
                       results=results, summary=summary)
    print_status(str(Path("artifacts") / args.run_id / out_name), "success", summary)