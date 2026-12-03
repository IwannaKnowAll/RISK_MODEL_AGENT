# -*- coding: utf-8 -*-
# tests/test_common_compute.py — L1 金样本:等频分箱/卡方合并/WOE·IV/PSI/AUC·KS(AGENTS.md 8.1)
# 手算金样本容差 1e-6;交叉基准:IV/PSI 与 toad 对照(无零格样本,toad 无平滑),AUC/KS 与 sklearn 对照
import math

import numpy as np
import pytest
import toad
from sklearn.metrics import roc_auc_score, roc_curve

from common.binning import MISSING, apply_bins, chi_merge, equal_freq_bins
from common.metrics import auc, ks, psi, woe_iv

TOL = 1e-6

#============== 等频分箱 ===============

def test_equal_freq_edges_golden():
    """金样本:x=1..10,2 箱 → 分位点 [1, 5.5, 10](手算中位数 5.5)"""
    edges = equal_freq_bins(np.arange(1, 11), 2)
    assert np.allclose(edges, [1.0, 5.5, 10.0], atol=TOL)


def test_equal_freq_constant_column():
    """常量列退化:分位点去重后单值 → [v,v] 单箱"""
    edges = equal_freq_bins([7.0] * 20, 6)
    assert np.allclose(edges, [7.0, 7.0], atol=TOL)


def test_equal_freq_all_nan():
    """全空列:无非空箱,返回空边界"""
    assert len(equal_freq_bins([np.nan] * 10, 6)) == 0


def test_equal_freq_ignores_nan():
    """空值不参与分位点:x=1..10 混入 nan,边界与非空一致"""
    x = list(np.arange(1, 11)) + [np.nan] * 5
    assert np.allclose(equal_freq_bins(x, 2), [1.0, 5.5, 10.0], atol=TOL)

#============== 边界应用 ===============

def test_apply_bins_convention():
    """左闭右开、末箱含最大值、越界归首/末箱、空值归 MISSING(手算)"""
    edges = np.array([0.0, 5.0, 10.0])
    x = [-1.0, 0.0, 4.9, 5.0, 9.9, 10.0, 11.0, np.nan]
    assert list(apply_bins(x, edges)) == [0, 0, 0, 1, 1, 1, 1, MISSING]


def test_apply_bins_constant_edges():
    """常量列 [v,v]:非空全归箱 0,空值 MISSING"""
    assert list(apply_bins([7.0, 7.0, np.nan], [7.0, 7.0])) == [0, 0, MISSING]


def test_apply_bins_empty_edges():
    """空边界(全空列):全部 MISSING"""
    assert list(apply_bins([np.nan, np.nan], [])) == [MISSING, MISSING]

#============== 卡方合并 ===============

def _merge_sample():
    """4 初箱样本(箱值 0.5/1.5/2.5/3.5):bad/good = [5,5],[5,5],[1,9],[9,1]
    相邻箱 0/1 分布相同 → 卡方 0,必最先合并"""
    x, y = [], []
    for v, b, g in [(0.5, 5, 5), (1.5, 5, 5), (2.5, 1, 9), (3.5, 9, 1)]:
        x += [v] * (b + g)
        y += [1] * b + [0] * g
    return np.array(x), np.array(y)


def test_chi_merge_zero_chi_first():
    """金样本:合并至 3 箱,卡方 0 的相邻箱 0/1 先合并 → 边界 [0,2,3,4](手算)"""
    x, y = _merge_sample()
    edges = chi_merge(x, y, [0.0, 1.0, 2.0, 3.0, 4.0], max_bins=3)
    assert np.allclose(edges, [0.0, 2.0, 3.0, 4.0], atol=TOL)


def test_chi_merge_to_two_bins():
    """金样本:合并至 2 箱;第二轮 chi(箱01,箱2)≈4.594 < chi(箱2,箱3)=12.8 → 边界 [0,3,4](手算)"""
    x, y = _merge_sample()
    edges = chi_merge(x, y, [0.0, 1.0, 2.0, 3.0, 4.0], max_bins=2)
    assert np.allclose(edges, [0.0, 3.0, 4.0], atol=TOL)


def test_chi_merge_missing_not_merged():
    """missing 箱不参与合并:混入 100 空值行,边界与无空值时一致"""
    x, y = _merge_sample()
    x2 = np.concatenate([x, [np.nan] * 100])
    y2 = np.concatenate([y, ([1, 0] * 50)])
    edges = chi_merge(x2, y2, [0.0, 1.0, 2.0, 3.0, 4.0], max_bins=3)
    assert np.allclose(edges, [0.0, 2.0, 3.0, 4.0], atol=TOL)


def test_chi_merge_noop_when_le_max():
    """初箱数已 ≤ max_bins:边界原样返回"""
    x, y = _merge_sample()
    edges = chi_merge(x, y, [0.0, 1.0, 2.0, 3.0, 4.0], max_bins=6)
    assert np.allclose(edges, [0.0, 1.0, 2.0, 3.0, 4.0], atol=TOL)


def test_chi_merge_degenerate():
    """常量列 [v,v] 与全空空边界:原样返回不报错"""
    assert np.allclose(chi_merge([7.0] * 5, [1, 0] * 2 + [1], [7.0, 7.0], 6), [7.0, 7.0])
    assert len(chi_merge([np.nan] * 3, [1, 0, 1], [], 6)) == 0

#============== WOE / IV ===============

def test_woe_iv_golden_with_missing():
    """金样本:20 行 3 非空箱+1 missing 箱,bad=[5,2,1,2] good=[2,5,3,0](Bad=Good=10)
    missing 箱 good=0 → 占比 floor 1e-6;手算 woe=[ln2.5, ln0.4, ln(1/3), ln(2e5)]"""
    bad, good = [5, 2, 1, 2], [2, 5, 3, 0]
    woe, iv_part, iv = woe_iv(bad, good)
    exp_woe = [math.log(2.5), math.log(0.4), math.log(1 / 3), math.log(0.2 / 1e-6)]
    exp_part = [(0.5 - 0.2) * exp_woe[0], (0.2 - 0.5) * exp_woe[1],
                (0.1 - 0.3) * exp_woe[2], (0.2 - 1e-6) * exp_woe[3]]
    assert np.allclose(woe, exp_woe, atol=TOL)
    assert np.allclose(iv_part, exp_part, atol=TOL)
    assert iv == pytest.approx(sum(exp_part), abs=TOL)


def test_woe_iv_golden_no_zero_cell():
    """金样本:20 行无零格,bad=[4,1,3,2] good=[1,4,3,2] → iv=0.6*ln4(手算)"""
    woe, iv_part, iv = woe_iv([4, 1, 3, 2], [1, 4, 3, 2])
    assert np.allclose(woe, [math.log(4), math.log(0.25), 0.0, 0.0], atol=TOL)
    assert iv == pytest.approx(0.6 * math.log(4), abs=TOL)


def test_woe_iv_toad_cross():
    """交叉基准:无零格样本展开为行级字符串箱标签,toad.IV 逐箱与合计对照(容差 1e-6)"""
    labels = np.array(["b0"] * 5 + ["b1"] * 5 + ["b2"] * 6 + ["missing"] * 4)
    y = np.array([1] * 4 + [0] + [1] + [0] * 4 + [1] * 3 + [0] * 3 + [1] * 2 + [0] * 2)
    iv_toad, sub = toad.IV(labels, y, return_sub=True)
    woe, iv_part, iv = woe_iv([4, 1, 3, 2], [1, 4, 3, 2])
    assert iv == pytest.approx(float(iv_toad), abs=TOL)
    assert np.allclose(iv_part, [sub[k] for k in ["b0", "b1", "b2", "missing"]], atol=TOL)


def test_woe_iv_all_good():
    """边界:标签全 0(Bad=0),占比 floor 后 IV 有限且为正,不抛异常"""
    woe, iv_part, iv = woe_iv([0, 0], [5, 5])
    assert np.allclose(woe, [math.log(1e-6 / 0.5)] * 2, atol=TOL)
    assert np.isfinite(iv) and iv > 0

#============== PSI ===============

def test_psi_golden():
    """金样本:两群体 2 箱占比 e=[0.5,0.5] a=[0.9,0.1] → 0.4*ln1.8−0.4*ln0.2(手算)"""
    val = psi([0.5, 0.5], [0.9, 0.1])
    assert val == pytest.approx(0.4 * math.log(1.8) - 0.4 * math.log(0.2), abs=TOL)


def test_psi_smoothing():
    """边界:占比 0 置 1e-6,e=[1,0] a=[0,1] → 2*(1−1e-6)*ln(1e6)(手算)"""
    val = psi([1.0, 0.0], [0.0, 1.0])
    assert val == pytest.approx(2 * (1 - 1e-6) * math.log(1e6), abs=TOL)


def test_psi_toad_cross():
    """交叉基准:3 箱两群体均非空,toad.metrics.PSI 对照(容差 1e-6)"""
    base = np.array(["b0"] * 50 + ["b1"] * 30 + ["b2"] * 20)
    test = np.array(["b0"] * 20 + ["b1"] * 30 + ["b2"] * 50)
    val = psi([50, 30, 20], [20, 30, 50])
    assert val == pytest.approx(float(toad.metrics.PSI(test, base)), abs=TOL)

#============== AUC / KS ===============

def test_auc_ks_golden():
    """金样本:y=[0,0,1,1] score=[0.1,0.4,0.35,0.8] → AUC=0.75 KS=0.5(手算)"""
    y, score = [0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]
    assert auc(y, score) == pytest.approx(0.75, abs=TOL)
    assert ks(y, score) == pytest.approx(0.5, abs=TOL)


def test_auc_ks_sklearn_cross():
    """交叉基准:200 行合成样本(seed 42)与 sklearn roc_auc_score/roc_curve 对照"""
    rng = np.random.default_rng(42)
    y = rng.integers(0, 2, 200)
    score = rng.random(200)
    assert auc(y, score) == pytest.approx(roc_auc_score(y, score), abs=TOL)
    fpr, tpr, _ = roc_curve(y, score)
    assert ks(y, score) == pytest.approx(float(np.max(tpr - fpr)), abs=TOL)