# -*- coding: utf-8 -*-
# tools/common/score.py — 概率转分数,口径见 AGENT/modeling_agent.md「score 口径」
import numpy as np


def calc_score(pred, expn, intv, eps):
    """score = int(ln((1-p)/p) × expn/ln2 − intv),向零截断取整;
    pred 先 clip 到 [eps, 1-eps](定义域口径,非兜底);分数越大预测坏率越低。
    参数来自 config「score」:expn(坏率翻倍分数)、intv(基准分)、eps"""
    p = np.clip(np.asarray(pred, dtype=float), eps, 1 - eps)
    raw = np.log((1 - p) / p) * expn / np.log(2) - intv
    return np.trunc(raw).astype(np.int64)