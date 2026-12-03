# -*- coding: utf-8 -*-
# tools/common/rules.py — screen_rules 保留条件公共判定,规则初筛/指标终筛复用
# 语义事实源:AGENT/screen_agent.md「screen_rules 语义」;源自 mocks/_helpers.py 迁移
import operator

_OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def rule_passes(v, op, value):
    """screen_rules 保留条件判定:满足 op 则通过"""
    if op == "is in list":
        return v in value
    if op == "is not in list":
        return v not in value
    return _OPS[op](float(v), value)