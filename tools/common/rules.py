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