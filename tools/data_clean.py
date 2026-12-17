# -*- coding: utf-8 -*-
# tools/data_clean.py — 拼表前清洗(pre_join_clean),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 列名映射 → 仅指标列按指标级 clean_rules 特殊值替换(默认 nan,可自定义数值) → ds 格式化 → 月份派生(可选)
# 执行门控:清洗前置分析信封 user_confirmed=true 才执行(决策门控非数据输入依赖)
# 成功产 artifact {run_id}_pre_join_clean.json + data/{run_id}_X_Cleaned<file_key>.csv 与 data/{run_id}_Y_Cleaned.csv;
# 失败信封落 errors/(AGENTS.md「产物落库协议」5.3)
# --analyze:清洗前置分析(分析 Agent 触发),指标统计 feature_stats 与预填 clean_values 落分析文件,不执行清洗
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

import numpy as np
import pandas as pd

from common.artifact import (BusinessError, InvalidDataError, _extract_params,
                             print_status, read_latest, write_artifact)
from common.io_utils import load_table

STEP = "pre_join_clean"
TOOL = "tools/data_clean.py"


def _parse_dates(series, col):
    """日期解析:先转字符串再 mixed 解析,兼容 2024-10-31 与整型 20241031(直吃整型会按 epoch 纳秒误析)。
    原值非空但解析失败 → InvalidDataError(退出码 4),含列名与违规示例"""
    parsed = pd.to_datetime(series.astype("string"), format="mixed", errors="coerce")
    bad = series.notna() & parsed.isna()
    if bad.any():
        examples = series[bad].drop_duplicates().head(5).tolist()
        raise InvalidDataError(f"日期列 {col} 存在无法解析的值,示例: {examples}",
                               "修正该列日期格式(支持 2024-10-31 或 20241031)后重跑拼表前清洗(pre_join_clean)")
    return parsed


def clean(cfg, run_id):
    """读已确认的列角色信封与清洗前置分析确认门控,逐文件改名/特殊值替换/日期格式化/月份派生,落清洗 csv"""
    roles_env = read_latest(run_id, "column_role_infer")
    roles_res = roles_env["results"]
    if not roles_res.get("user_confirmed"):
        raise BusinessError("列角色未确认,禁止清洗", "先确认列角色推断(column_role_infer)角色卡后重跑拼表前清洗(pre_join_clean)")
    # 执行门控:复核清洗前置分析信封 user_confirmed=true(口径见 AGENT/analysis_agent.md「清洗前置分析」)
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
        df = load_table(path)
        details = []  # 处理明细 [{action,col,rule,n_rows}],口径见 AGENT/preprocess_agent.md「拼表前清洗」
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
            parsed = _parse_dates(df[col], col)
            details.append({"action": "ds_format", "col": col, "rule": "日期 → %Y%m%d",
                            "n_rows": int(parsed.notna().sum())})
            df[col] = parsed.dt.strftime("%Y%m%d")
        month_derived = None
        if kind == "Y" and d.get("month_derive_from"):
            src = d["month_derive_from"]
            if src not in df.columns:
                raise InvalidDataError(f"月份派生源列 {src} 缺失", "检查 config month_derive_from 与 data_Y 列名后重跑拼表前清洗(pre_join_clean)")
            if df[src].isna().any():
                raise InvalidDataError(f"月份派生源列 {src} 存在空值", "补齐日期列空值后重跑拼表前清洗(pre_join_clean)")
            df[d["month_col"]] = _parse_dates(df[src], src).dt.strftime("%Y%m").astype(int)
            month_derived = {"from": src, "n_rows": len(df)}
            details.append({"action": "month_derive", "col": d["month_col"],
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


def _py(v):
    """numpy 标量转 Python 原生类型,保证 JSON 可序列化"""
    return v.item() if hasattr(v, "item") else v


def clean_analysis(cfg, run_id, tool=TOOL):
    """清洗前置分析(--analyze,分析 Agent 触发,口径见 AGENT/analysis_agent.md「清洗前置分析」):
    逐 X 文件全量读取,按 column_mapping 改名后仅取 feature 列,产指标统计与预填替换值,
    落分析信封 {run_id}_analysis_pre_join_clean.json:
    - feature_stats:逐列 count/null_count/topN 高频值及占比/分位点/预设命中数(clean_presets 子串匹配展开)
    - clean_values:逐 feature 列 {file_key,col,values,fill:null} 预填,values=该列实际命中的预设值(无命中空)
    llm_advice 初始 null 由分析 Agent 写回;user_confirmed=false 等替换确认;不执行清洗、不写清洗 csv"""
    ca = cfg.get("clean_analysis")
    if ca is None:
        raise BusinessError("缺少 clean_analysis 参数",
                            "在 run config 补全 clean_analysis(top_n/quantiles)后重跑清洗前置分析",
                            code="missing_param")
    if not isinstance(ca, dict):
        raise BusinessError("clean_analysis 须为对象",
                            "修正 run config 的 clean_analysis 为对象后重跑清洗前置分析", code="invalid_param")
    top_n, quantiles = ca.get("top_n"), ca.get("quantiles")
    if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n <= 0:
        raise BusinessError("clean_analysis.top_n 须为正整数",
                            "修正 run config 的 clean_analysis.top_n 后重跑清洗前置分析", code="invalid_param")
    if (not isinstance(quantiles, list) or not quantiles
            or not all(isinstance(q, (int, float)) and not isinstance(q, bool) and 0 < q < 1 for q in quantiles)
            or quantiles != sorted(quantiles)):
        raise BusinessError("clean_analysis.quantiles 须为升序且均在 (0,1) 的非空数值列表",
                            "修正 run config 的 clean_analysis.quantiles 后重跑清洗前置分析", code="invalid_param")
    env = read_latest(run_id, "column_role_infer")
    roles = env["results"]["column_roles"]
    d = cfg["data"]
    mapping = d.get("column_mapping") or {}
    presets = d.get("clean_presets") or []
    feature_stats, clean_values = [], []
    for path in d["data_x"]:
        fk = Path(path).stem
        df = load_table(path).rename(columns=mapping.get(fk, {}))
        feat_cols = [r["new_name"] for r in roles if r["file_key"] == fk and r["role"] == "feature"]
        for col in feat_cols:
            if col not in df.columns:
                raise InvalidDataError(f"原始文件 {path} 缺 feature 列 {col}(按 column_mapping 改名后)",
                                       "核对列角色与 column_mapping 后重跑清洗前置分析")
            s = df[col]
            vals = s.dropna().to_numpy(dtype=float)
            top_values = [{"value": _py(v), "count": int(c), "ratio": round(int(c) / len(s), 6)}
                          for v, c in s.value_counts().head(top_n).items()]
            row = {"file_key": fk, "col": col, "count": int(len(vals)),
                   "null_count": int(s.isna().sum()), "top_values": top_values}
            for q in quantiles:
                row[f"P{int(round(q * 100))}"] = round(float(np.quantile(vals, q)), 6) if len(vals) else None
            preset_hits, prefill = [], []
            for p in presets:
                if p["col_pattern"] not in col:
                    continue
                preset_hits.append({"col_pattern": p["col_pattern"], "values": p["values"],
                                    "count": int(s.isin(p["values"]).sum())})
                for v in p["values"]:
                    if bool((s == v).any()) and v not in prefill:
                        prefill.append(v)
            row["preset_hits"] = preset_hits
            feature_stats.append(row)
            clean_values.append({"file_key": fk, "col": col, "values": prefill, "fill": None})
    results = {"feature_stats": feature_stats, "clean_values": clean_values,
               "llm_advice": None, "user_confirmed": False}
    summary = {"n_files": len(d["data_x"]), "n_features": len(feature_stats)}
    write_artifact(run_id, STEP, tool, params={"mode": "analyze", "clean_analysis": ca},
                   status="success", results=results, summary=summary,
                   name=f"{run_id}_analysis_{STEP}.json")
    return results, summary


if __name__ == "__main__":
    # 自定义 main:--analyze 只落分析文件;常规路径落清洗信封,失败信封名与分析路由同源(server._err_step 口径)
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