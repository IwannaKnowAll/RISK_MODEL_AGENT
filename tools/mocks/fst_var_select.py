# -*- coding: utf-8 -*-
# tools/mocks/fst_var_select.py — MOCK:规则初筛(fst_var_select),不新增 artifact(AGENTS.md 2.4)
# kept/reason 写回统计宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值;口径见 AGENT/screen_agent.md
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
    env_path = Path("artifacts") / f"{run_id}_stat_wide_merge.json"
    env_path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"waterfall": waterfall}, {"input_features": n0, "survivors": sum(kept)}


if __name__ == "__main__":
    # 成功路径不新增 artifact,不走 cli_main;失败信封仍落 errors/(协议 5.3),异常映射与 cli_main 一致
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = {"screen_rules": cfg.get("screen_rules"), "screen_options": cfg.get("screen_options")}
    try:
        results, summary = fst_var_select(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"},
                             out_dir="errors")
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint},
                             out_dir="errors")
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, "fst_var_select", TOOL, params=params, status="error",
                             error=err, out_dir="errors")
        print_status(out, "error", {})
        sys.exit(2)
    # 状态行 out 指向承载瀑布表的 stat_wide_merge 信封
    print_status(str(Path("artifacts") / f"{args.run_id}_stat_wide_merge.json"), "success", summary)