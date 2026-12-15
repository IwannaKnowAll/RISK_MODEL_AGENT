# -*- coding: utf-8 -*-
# tools/mocks/fst_var_select.py — MOCK:规则初筛(fst_var_select),不新增 artifact(AGENTS.md 2.4)
# kept/reason 写回统计宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值;口径见 AGENT/screen_agent.md
# --analyze:初筛前置分析(分析 Agent 触发),三表委托真实实现,llm_advice 确定性占位(均衡预设),不执行筛选
import argparse
import fnmatch
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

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
    """MOCK 初筛前置分析(--analyze):三表委托真实实现(确定性计算,mock 直接复用逻辑);
    llm_advice 确定性占位:取均衡预设规则(阈值均出自敏感性候选),信封 schema 与真实实现一致"""
    from fst_var_select import fst_analysis as real_analysis
    results, summary = real_analysis(cfg, run_id, tool=TOOL)
    presets = results.get("presets") or []
    balanced = next((p for p in presets if p["preset"] == "balanced"), presets[0] if presets else None)
    suggested = balanced["rules"] if balanced else []
    advice = {"text": ("MOCK:确定性初筛建议占位,建议采用均衡预设阈值,明细见方案对比表"
                       if balanced else "MOCK:确定性初筛建议占位,无可用预设"),
              "suggested_rules": suggested, "note": "仅参考建议，不构成决策"}
    results["llm_advice"] = advice
    write_artifact(run_id, "fst_var_select", TOOL,
                   params={"mode": "analyze", "screen_analysis": cfg.get("screen_analysis")},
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