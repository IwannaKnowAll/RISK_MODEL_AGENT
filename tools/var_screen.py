# -*- coding: utf-8 -*-
# tools/var_screen.py — 规则初筛(rule_screen),口径见 AGENT/screen_agent.md「步骤详细口径」
# 成功路径不新增 artifact:kept/reason 写回宽表 csv,瀑布表写入 stat_wide_merge 信封 results.waterfall
# 规则一律解析 config screen_rules(保留条件语义),禁止写死阈值
# 裁决(2026-12-03):初筛存活 0 个指标 → business_error(退出码 2),提示调整阈值后重跑,不写回宽表/信封
import argparse
import fnmatch
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import pandas as pd

from common.artifact import BusinessError, InvalidDataError, print_status, read_latest, write_artifact
from common.rules import rule_passes

STEP = "rule_screen"
TOOL = "tools/var_screen.py"

_OPS_ENUM = (">", ">=", "<", "<=", "is in list", "is not in list")
_LEVELS = ("exclude", "warn")


def _validate_rules(cfg):
    """screen_rules 缺参/非法参校验(AGENT/screen_agent.md「缺参引导」),失败落 errors/ 退出码 2"""
    rules = cfg.get("screen_rules")
    if rules is None:
        raise BusinessError("缺少 screen_rules 参数", "在 run config 补全 screen_rules 后重跑本步",
                            code="missing_param")
    if not isinstance(rules, list):
        raise BusinessError("screen_rules 须为列表", "修正 run config 的 screen_rules 为规则列表后重跑本步",
                            code="invalid_param")
    for i, rule in enumerate(rules):
        def _bad(msg):
            raise BusinessError(f"screen_rules[{i}] {msg}", "修正 run config 的 screen_rules 后重跑本步",
                                code="invalid_param")
        if not isinstance(rule, dict) or not {"stat", "op", "value", "level"} <= set(rule):
            _bad("须为含 stat/op/value/level 四键的对象")
        if not isinstance(rule["stat"], str) or not rule["stat"]:
            _bad("stat 须为非空字符串")
        if rule["op"] not in _OPS_ENUM:
            _bad(f"op 非法:{rule['op']!r},须属 {_OPS_ENUM}")
        if rule["level"] not in _LEVELS:
            _bad(f"level 非法:{rule['level']!r},须属 {_LEVELS}")
        if rule["op"] in ("is in list", "is not in list"):
            if not isinstance(rule["value"], list):
                _bad("op 为列表判定时 value 须为列表")
        elif isinstance(rule["value"], bool) or not isinstance(rule["value"], (int, float)):
            _bad("value 须为数值")


def rule_screen(cfg, run_id):
    """逐规则顺序评估仍存活指标;null 跳过+预警,warn 仅标记,exclude 剔除。
    gain_ratio 规则跳过(受 drop_low_importance 开关控制,仅指标终筛执行)。
    kept/reason 写回宽表 csv,瀑布表写回 stat_wide_merge 信封;存活 0 → business_error"""
    _validate_rules(cfg)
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
    env_path = Path("artifacts") / f"{run_id}_stat_wide_merge.json"
    env_path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"waterfall": waterfall}, {"input_features": n0, "survivors": survivors}


if __name__ == "__main__":
    # 成功路径不新增 artifact,不走 cli_main;失败信封仍落 errors/(协议 5.3),异常映射与 cli_main 一致
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = {"screen_rules": cfg.get("screen_rules"), "screen_options": cfg.get("screen_options")}
    try:
        results, summary = rule_screen(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"},
                             out_dir="errors")
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint},
                             out_dir="errors")
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, STEP, TOOL, params=params, status="error",
                             error=err, out_dir="errors")
        print_status(out, "error", {})
        sys.exit(2)
    # 状态行 out 指向承载瀑布表的 stat_wide_merge 信封
    print_status(str(Path("artifacts") / f"{args.run_id}_stat_wide_merge.json"), "success", summary)