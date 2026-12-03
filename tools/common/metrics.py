# -*- coding: utf-8 -*-
# tools/common/metrics.py — IV/WOE/PSI/AUC/KS 公式实现,公式口径见 AGENT/stats_agent.md「步骤详细口径」
import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve

SMOOTH = 1e-6  # 占比 floor 平滑防除零(IV 与 PSI 一致)

#============== WOE / IV ===============

def _proportions(counts):
    """计数(或占比)归一化为占比,占比 0 置 1e-6;总数为 0 时全零再 floor"""
    counts = np.asarray(counts, dtype=float)
    total = counts.sum()
    p = counts / total if total > 0 else np.zeros_like(counts)
    return np.maximum(p, SMOOTH)


def woe_iv(bad, good):
    """按箱计算 WOE 与 IV:WOE_i=ln((bad_i/Bad)/(good_i/Good));IV=Σ(bad_i/Bad−good_i/Good)×WOE_i。
    占比 0 置 1e-6;missing 箱作为普通箱传入并入求和。返回 (woe 数组, iv_part 数组, iv 合计)"""
    pb, pg = _proportions(bad), _proportions(good)
    woe = np.log(pb / pg)
    iv_part = (pb - pg) * woe
    return woe, iv_part, float(iv_part.sum())

#============== PSI ===============

def psi(expected, actual):
    """PSI=Σ(a_i−e_i)×ln(a_i/e_i),入参为基准/对比群体逐箱占比(或计数,内部归一化);
    占比 0 置 1e-6(公式口径见 AGENT/stats_agent.md「步骤详细口径」)"""
    e, a = _proportions(expected), _proportions(actual)
    return float(((a - e) * np.log(a / e)).sum())

#============== AUC / KS ===============

def auc(y, score):
    """AUC,直接调用 sklearn roc_auc_score(不造轮子)"""
    return float(roc_auc_score(y, score))


def ks(y, score):
    """KS = max(TPR−FPR),基于 sklearn roc_curve"""
    fpr, tpr, _ = roc_curve(y, score)
    return float(np.max(tpr - fpr))