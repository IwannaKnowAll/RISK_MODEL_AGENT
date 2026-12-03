# -*- coding: utf-8 -*-
# tools/common/binning.py — 等频分箱、卡方合并、missing 箱处理,口径见 AGENT/stats_agent.md「步骤详细口径」
import numpy as np
import pandas as pd

MISSING = -1  # missing 箱哨兵:apply_bins 对空值的编码

#============== 等频分箱 ===============

def equal_freq_bins(x, n_bins):
    """仅非空样本等频分箱,返回去重后的分位边界数组。
    常量列退化为 [v,v] 单箱;全空列返回空数组(无非空箱)"""
    s = pd.Series(x).dropna().to_numpy(dtype=float)
    if len(s) == 0:
        return np.array([], dtype=float)
    edges = np.unique(np.quantile(s, np.linspace(0, 1, n_bins + 1)))
    if len(edges) == 1:
        edges = np.repeat(edges, 2)
    return edges


def apply_bins(x, edges):
    """按给定边界分箱:左闭右开 [lo,hi),末箱含最大值;越界值归首/末箱。
    空值 → MISSING;空边界(全空列)→ 全部 MISSING。同一套边界可套任意群体(IV/PSI 共用)"""
    s = pd.Series(x).to_numpy(dtype=float)
    codes = np.full(len(s), MISSING, dtype=int)
    nn = ~np.isnan(s)
    if len(edges) >= 2 and nn.any():
        codes[nn] = np.searchsorted(edges[1:-1], s[nn], side="right")
    return codes

#============== 卡方合并 ===============

def _chi2_pair(b1, g1, b2, g2):
    """相邻两箱 2×2 列联表卡方值;期望频数为 0 时按 0.5 计防除零"""
    obs = np.array([[b1, g1], [b2, g2]], dtype=float)
    total = obs.sum()
    if total == 0:
        exp = np.zeros_like(obs)
    else:
        exp = obs.sum(axis=1, keepdims=True) * obs.sum(axis=0, keepdims=True) / total
    exp = np.where(exp == 0, 0.5, exp)
    return float(((obs - exp) ** 2 / exp).sum())


def chi_merge(x, y, edges, max_bins):
    """卡方合并:自初始边界 edges 出发,逐轮合并卡方值最小的相邻箱对,直至箱数 ≤ max_bins。
    missing 箱不参与合并(空值样本剔除);返回合并后的边界数组。
    初始边界由调用方以 equal_freq_bins(x, iv_init_bins) 生成,参数均来自 config"""
    edges = np.asarray(edges, dtype=float)
    if len(edges) < 2:
        return edges
    s = pd.Series(x).to_numpy(dtype=float)
    yy = pd.Series(y).to_numpy(dtype=float)
    nn = ~np.isnan(s)
    codes = apply_bins(s[nn], edges)
    yy = yy[nn]
    k = len(edges) - 1
    bad = np.array([((codes == i) & (yy == 1)).sum() for i in range(k)], dtype=float)
    good = np.array([((codes == i) & (yy == 0)).sum() for i in range(k)], dtype=float)
    bounds = list(edges)
    while k > max_bins:
        chis = [_chi2_pair(bad[i], good[i], bad[i + 1], good[i + 1]) for i in range(k - 1)]
        i = int(np.argmin(chis))
        bad[i] += bad[i + 1]
        good[i] += good[i + 1]
        bad = np.delete(bad, i + 1)
        good = np.delete(good, i + 1)
        del bounds[i + 1]
        k -= 1
    return np.array(bounds, dtype=float)