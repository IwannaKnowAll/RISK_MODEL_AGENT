# -*- coding: utf-8 -*-
# tools/common/rules.py — screen_rules 保留条件公共判定与参数校验,规则初筛/指标终筛复用
# 语义事实源:AGENT/screen_agent.md「screen_rules 语义」;源自 mocks/_helpers.py 迁移
import operator

from common.artifact import BusinessError

_OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
_OPS_ENUM = (">", ">=", "<", "<=", "is in list", "is not in list")
_LEVELS = ("exclude", "warn")


def rule_passes(v, op, value):
    """screen_rules 保留条件判定:满足 op 则通过"""
    if op == "is in list":
        return v in value
    if op == "is not in list":
        return v not in value
    return _OPS[op](float(v), value)


def validate_rules(cfg):
    """screen_rules 缺参/非法参校验(AGENT/screen_agent.md「缺参引导」),失败落 errors/ 退出码 2;
    源自 tools/fst_var_select.py 迁移(第 13 项),规则初筛/指标终筛共用"""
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


def validate_suggested_clean(suggested, clean_values, feature_stats, presets):
    """LLM suggested_clean 校验(清洗前置分析,AGENTS.md 3.1 例外三):
    逐行 {file_key,col,values,fill};(file_key,col) 须属预填 clean_values 指标集;
    values 元素须取自该列候选(topN 高频值)∪匹配预设值;fill 为 null 或数值;
    返回错误信息,合法返回 None"""
    if not isinstance(suggested, list):
        return "suggested_clean 须为列表"
    valid_cols = {(r["file_key"], r["col"]) for r in clean_values}
    cand = {}
    for row in feature_stats:
        allowed = {v["value"] for v in row.get("top_values", [])}
        for p in presets:
            if p["col_pattern"] in row["col"]:
                allowed |= set(p["values"])
        cand[(row["file_key"], row["col"])] = allowed
    for i, s in enumerate(suggested):
        if not isinstance(s, dict) or not {"file_key", "col", "values", "fill"} <= set(s):
            return f"suggested_clean[{i}] 须为含 file_key/col/values/fill 四键的对象"
        key = (s["file_key"], s["col"])
        if key not in valid_cols:
            return f"suggested_clean[{i}] 指标不属于 feature 列:{key}"
        if not isinstance(s["values"], list):
            return f"suggested_clean[{i}] values 须为列表"
        if any(v not in cand.get(key, set()) for v in s["values"]):
            return f"suggested_clean[{i}] values 须取自该列高频值候选或预设值"
        fill = s["fill"]
        if fill is not None and (isinstance(fill, bool) or not isinstance(fill, (int, float))):
            return f"suggested_clean[{i}] fill 须为 null 或数值"
    return None


def validate_suggested_rules(suggested, base_rules, sensitivity):
    """LLM suggested_rules 校验(初筛前置分析,AGENTS.md 3.1 例外):
    与 config screen_rules 逐项对应(stat/op/level 一致);exclude 级且敏感性覆盖的统计量
    阈值必须取自敏感性候选阈值,其余规则阈值与 config 一致;返回错误信息,合法返回 None"""
    if not isinstance(suggested, list) or len(suggested) != len(base_rules):
        return "suggested_rules 须为与 config screen_rules 等长的列表"
    cand = {s["stat"]: {c["threshold"] for c in s.get("candidates", [])} for s in sensitivity}
    for i, (s, b) in enumerate(zip(suggested, base_rules)):
        if not isinstance(s, dict) or any(s.get(k) != b[k] for k in ("stat", "op", "level")):
            return f"suggested_rules[{i}] stat/op/level 须与 config 一致"
        v = s.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return f"suggested_rules[{i}] value 须为数值"
        if b["level"] == "exclude" and b["stat"] in cand:
            if v not in cand[b["stat"]]:
                return f"suggested_rules[{i}] 阈值未取自敏感性候选阈值"
        elif v != b["value"]:
            return f"suggested_rules[{i}] 非 exclude 级规则阈值须与 config 一致"
    return None