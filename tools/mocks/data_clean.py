# -*- coding: utf-8 -*-
# tools/mocks/data_clean.py — MOCK:拼表前清洗(pre_join_clean)
# 列名映射 → 仅指标列按指标级 clean_rules 特殊值替换(默认 nan,可自定义数值) → ds 格式化 → 月份派生(可选)
# 执行门控:清洗前置分析信封 user_confirmed=true 才执行;产清洗 csv;口径见 AGENT/preprocess_agent.md
# --analyze:清洗前置分析(分析 Agent 触发),统计与预填委托真实实现,llm_advice 确定性占位,不执行清洗
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import (BusinessError, InvalidDataError, _extract_params,
                             print_status, read_latest, write_artifact)

STEP = "pre_join_clean"
TOOL = "tools/mocks/data_clean.py"


def clean(cfg, run_id):
    """MOCK 清洗:读已确认的列角色信封与分析确认门控,逐文件改名/替换/日期格式化,落清洗 csv"""
    roles_env = read_latest(run_id, "column_role_infer")
    roles_res = roles_env["results"]
    if not roles_res.get("user_confirmed"):
        raise BusinessError("列角色未确认,禁止清洗", "先确认列角色推断(column_role_infer)角色卡后重跑拼表前清洗(pre_join_clean)")
    # 执行门控:复核清洗前置分析信封 user_confirmed=true,与真实实现同口径
    ana_path = Path("artifacts") / run_id / f"{run_id}_analysis_{STEP}.json"
    if not ana_path.exists():
        raise BusinessError("清洗前置分析信封缺失,禁止清洗",
                            "先完成清洗前置分析并在清洗确认卡确认替换值后重跑拼表前清洗(pre_join_clean)")
    ana = json.loads(ana_path.read_text(encoding="utf-8"))
    if not (ana.get("results") or {}).get("user_confirmed"):
        raise BusinessError("清洗替换值未确认,禁止清洗",
                            "先在清洗确认卡逐列确认替换值后重跑拼表前清洗(pre_join_clean)")
    d = cfg["data"]
    mapping = d.get("column_mapping") or {}
    rules = d.get("clean_rules") or []
    ds_cols = d.get("ds_cols") or []
    roles = roles_res["column_roles"]
    files = [(Path(x).stem, x, "X") for x in d["data_x"]] + [(Path(d["data_y"]).stem, d["data_y"], "Y")]
    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)
    file_summary = {}
    for fk, path, kind in files:
        df = pd.read_csv(path)
        details = []  # 处理明细 [{action,col,rule,n_rows}],与真实实现同口径
        fk_map = mapping.get(fk, {})
        for old, new in fk_map.items():
            if old in df.columns:
                details.append({"action": "rename", "col": old, "rule": f"{old} → {new}", "n_rows": len(df)})
        df = df.rename(columns=fk_map)
        # 仅指标列(role=feature,以 new_name 匹配改名后列名)执行指标级特殊值替换
        feat_cols = [r["new_name"] for r in roles if r["file_key"] == fk and r["role"] == "feature"]
        hits = {}
        for rule in rules:
            if rule["file_key"] != fk:
                continue
            col, values, fill = rule["col"], rule["values"], rule.get("fill")
            n = 0
            if values and col in feat_cols and col in df.columns:
                mask = df[col].isin(values)
                n = int(mask.sum())
                if n:
                    details.append({"action": "special_replace", "col": col,
                                    "rule": f"值 {values} → {fill if fill is not None else 'nan'}",
                                    "n_rows": n})
                df.loc[mask, col] = np.nan if fill is None else fill
            hits[col] = n
        ds_done = [c for c in ds_cols if c in df.columns]
        for col in ds_done:
            parsed = pd.to_datetime(df[col])
            details.append({"action": "ds_format", "col": col, "rule": "日期 → %Y%m%d",
                            "n_rows": int(parsed.notna().sum())})
            df[col] = parsed.dt.strftime("%Y%m%d")
        month_derived = None
        if kind == "Y" and d.get("month_derive_from"):
            src = d["month_derive_from"]
            if df[src].isna().any():
                raise InvalidDataError(f"月份派生源列 {src} 存在空值", "补齐日期列空值后重跑拼表前清洗(pre_join_clean)")
            df["month"] = pd.to_datetime(df[src], format="%Y%m%d").dt.strftime("%Y%m").astype(int)
            month_derived = {"from": src, "n_rows": len(df)}
            details.append({"action": "month_derive", "col": "month",
                            "rule": f"{src} → %Y%m 整型", "n_rows": len(df)})
        # 单次写入:全部内存处理(改名/替换/ds 格式化/month 派生)完成后最终只写一次,禁止先写后派生再写
        out = out_dir / (f"{run_id}_X_Cleaned{fk}.csv" if kind == "X" else f"{run_id}_Y_Cleaned.csv")
        df.to_csv(out, index=False)
        file_summary[fk] = {"kind": kind, "rows": len(df), "out": str(out),
                            "rules_hit": hits, "ds_converted": ds_done, "month_derived": month_derived,
                            "details": details}
    results = {"files": file_summary}
    summary = {"files": len(file_summary),
               "special_replace": sum(sum(f["rules_hit"].values()) for f in file_summary.values())}
    return results, summary


def clean_analysis(cfg, run_id):
    """MOCK 清洗前置分析(--analyze):统计与预填委托真实实现(确定性计算,mock 直接复用逻辑);
    llm_advice 确定性占位:建议采用预填替换值(预设命中值 → nan),信封 schema 与真实实现一致"""
    from data_clean import clean_analysis as real_analysis
    results, summary = real_analysis(cfg, run_id, tool=TOOL)
    advice = {"text": "MOCK:确定性清洗建议占位,建议采用预填替换值(预设命中值 → nan),明细见指标统计表",
              "suggested_clean": [dict(r) for r in results["clean_values"]],
              "note": "仅参考建议，不构成决策"}
    results["llm_advice"] = advice
    write_artifact(run_id, STEP, TOOL,
                   params={"mode": "analyze", "clean_analysis": cfg.get("clean_analysis")},
                   status="success", results=results, summary=summary,
                   name=f"{run_id}_analysis_{STEP}.json")
    return results, summary


if __name__ == "__main__":
    # 自定义 main:--analyze 只落分析文件;常规路径落清洗信封,失败信封名与分析路由同源,与真实实现一致
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--analyze", action="store_true", help="清洗前置分析:只落分析文件,不执行清洗")
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = ({"mode": "analyze", "clean_analysis": cfg.get("clean_analysis")} if args.analyze
              else _extract_params(cfg, ["data.data_x", "data.data_y", "data.column_mapping",
                                         "data.clean_rules", "data.ds_cols",
                                         "data.month_derive_from", "data.month_col"]))
    err_name = (f"{args.run_id}_analysis_{STEP}.json" if args.analyze
                else f"{args.run_id}_{STEP}.json")
    try:
        results, summary = clean_analysis(cfg, args.run_id) if args.analyze else clean(cfg, args.run_id)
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
    if args.analyze:
        print_status(str(Path("artifacts") / args.run_id / err_name), "success", summary)
    else:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="success",
                             results=results, summary=summary)
        print_status(out, "success", summary)
    sys.exit(0)