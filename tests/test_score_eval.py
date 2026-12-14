# -*- coding: utf-8 -*-
# tests/test_score_eval.py — L1 金样本:概率转分数(calc_score)与 score 评估共用函数(common.eval_tables)
# 口径见 AGENT/modeling_agent.md「score 口径」;手算金样本容差 1e-6,AUC/KS ties 与 sklearn 对照
import numpy as np
import pytest
from scipy.stats import gaussian_kde
from sklearn.metrics import roc_auc_score, roc_curve

from common.artifact import BusinessError
from common.eval_tables import (bin_table, dist_plot_data, dist_stats, effect_monthly, effect_row, lift,
                                metric_cols, rank_label, rank_trials, score_psi_monthly, shape_stats)
from common.score import calc_score

RULES = {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2}


def test_calc_score_golden():
    """手算金样本(expn=150,intv=300,eps=1e-6):0.5→-300、0.25→-62、0.75→-537;
    0/1 触发 eps clip→2689/-3289(浮点 1-(1-eps)≠eps,非对称);0.51→-308 验证负值向零截断(非向下取整)"""
    pred = np.array([0.5, 0.25, 0.75, 0.0, 1.0, 0.51])
    got = calc_score(pred, expn=150, intv=300, eps=1e-6)
    assert got.dtype == np.int64
    np.testing.assert_array_equal(got, [-300, -62, -537, 2689, -3289, -308])


def test_calc_score_monotone():
    """分数越大预测坏率越低:pred 升序 → score 非增"""
    pred = np.linspace(0.01, 0.99, 50)
    score = calc_score(pred, expn=150, intv=300, eps=1e-6)
    assert np.all(np.diff(score) <= 0)


def test_metric_cols_ties_sklearn():
    """int 截断同分 ties:AUC/KS 与 sklearn 对 -score 对照(1e-6)"""
    y = np.array([0, 1, 0, 1, 1, 0], dtype=float)
    score = np.array([100, 100, 200, 200, 300, 300], dtype=np.int64)
    got = metric_cols(y, score, [0.5])
    fpr, tpr, _ = roc_curve(y, -score)
    assert got["auc"] == pytest.approx(roc_auc_score(y, -score), abs=1e-6)
    assert got["ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
    assert set(got) == {"ks", "auc", "lift_50pct"}


def test_lift_ascending_golden():
    """LIFT 手算:分数升序取 top(分数最低=风险最高);整体坏率 3/8,
    top25%=前 2 行(坏率 1)→8/3,top50%=前 4 行(坏率 0.5)→4/3"""
    y = np.array([1, 1, 0, 0, 1, 0, 0, 0], dtype=float)
    score = np.array([10, 20, 30, 40, 50, 60, 70, 80], dtype=np.int64)
    got = lift(y, score, [0.25, 0.5])
    assert got == {"25pct": pytest.approx(8 / 3, abs=1e-6), "50pct": pytest.approx(4 / 3, abs=1e-6)}


def test_lift_ties_stable():
    """同分 stable 排序保持原行序:全同分取首行(坏)→lift=1/0.25=4"""
    y = np.array([1, 0, 0, 0], dtype=float)
    score = np.array([5, 5, 5, 5], dtype=np.int64)
    assert lift(y, score, [0.25]) == {"25pct": pytest.approx(4.0, abs=1e-6)}


#============== effect_row / effect_monthly 模型效果表(手算金样本,裁决 2026-12-07)==============

def test_effect_row_golden():
    """整体效果行:total/bad/bad_rate + KS/AUC(sklearn -score 对照)+ LIFT 手算(8/3、4/3)"""
    y = np.array([1, 1, 0, 0, 1, 0, 0, 0], dtype=float)
    score = np.array([10, 20, 30, 40, 50, 60, 70, 80], dtype=np.int64)
    got = effect_row(y, score, [0.25, 0.5])
    assert got["total"] == 8 and got["bad"] == 3
    assert got["bad_rate"] == pytest.approx(3 / 8, abs=1e-6)
    fpr, tpr, _ = roc_curve(y, -score)
    assert got["ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
    assert got["auc"] == pytest.approx(roc_auc_score(y, -score), abs=1e-6)
    assert got["lift_25pct"] == pytest.approx(8 / 3, abs=1e-6)
    assert got["lift_50pct"] == pytest.approx(4 / 3, abs=1e-6)
    assert set(got) == {"total", "bad", "bad_rate", "ks", "auc", "lift_25pct", "lift_50pct"}


def test_effect_row_single_class():
    """单一类别群体:KS/AUC/LIFT 置 null,total/bad/bad_rate 正常"""
    y = np.zeros(6)
    got = effect_row(y, np.arange(6), [0.25])
    assert got["total"] == 6 and got["bad"] == 0 and got["bad_rate"] == 0.0
    assert got["ks"] is None and got["auc"] is None and got["lift_25pct"] is None


def test_effect_monthly_golden():
    """逐月效果:月份交错输入 → Total 行+month 升序;逐月 KS/AUC sklearn 对照、LIFT 手算;
    202511 组(y=[1,1,0,0],score=[10,30,50,70])lift25=lift50=2;202512 组 lift25=2、lift50=1"""
    y = np.array([1, 1, 1, 0, 0, 1, 0, 0], dtype=float)
    score = np.array([10, 20, 30, 40, 50, 60, 70, 80], dtype=np.int64)
    months = np.array([202511, 202512] * 4)
    rows = effect_monthly(y, score, months, [0.25, 0.5])
    assert [r["month"] for r in rows] == ["Total", 202511, 202512]
    total = rows[0]
    assert total["total"] == 8 and total["bad"] == 4 and total["bad_rate"] == pytest.approx(0.5, abs=1e-6)
    for r, m in zip(rows[1:], [202511, 202512]):
        mask = months == m
        assert r["total"] == 4 and r["bad"] == 2 and r["bad_rate"] == pytest.approx(0.5, abs=1e-6)
        fpr, tpr, _ = roc_curve(y[mask], -score[mask])
        assert r["ks"] == pytest.approx(float(np.max(tpr - fpr)), abs=1e-6)
        assert r["auc"] == pytest.approx(roc_auc_score(y[mask], -score[mask]), abs=1e-6)
    assert rows[1]["lift_25pct"] == pytest.approx(2.0, abs=1e-6)
    assert rows[1]["lift_50pct"] == pytest.approx(2.0, abs=1e-6)
    assert rows[2]["lift_25pct"] == pytest.approx(2.0, abs=1e-6)
    assert rows[2]["lift_50pct"] == pytest.approx(1.0, abs=1e-6)


def test_effect_monthly_single_class_month():
    """单类月:该月行 KS/AUC/LIFT null,计数字段正常;其余月不受影响"""
    y = np.array([1, 0, 1, 0, 0, 0, 0, 0], dtype=float)
    score = np.arange(8) * 10
    months = np.array([202511] * 4 + [202512] * 4)
    rows = effect_monthly(y, score, months, [0.25])
    r = rows[2]
    assert r["month"] == 202512 and r["total"] == 4 and r["bad"] == 0 and r["bad_rate"] == 0.0
    assert r["ks"] is None and r["auc"] is None and r["lift_25pct"] is None
    assert rows[1]["ks"] is not None


@pytest.mark.parametrize("score,shape", [
    (300 + np.arange(20), "高度集中"),                                # spread=15.2<50,pile=0.05 未超,skew=0
    (np.array([0] * 45 + [100] * 10 + [200] * 45), "边界堆积"),        # pile=0.45>0.05,spread=200,skew=0
    (np.concatenate([np.arange(100), [10000]]), "长尾偏斜"),           # skew≈9.89>2,spread=80,pile≈0.0099
    (np.array([0] * 95 + [1000] * 5), "高度集中|边界堆积|长尾偏斜"),    # spread=0,pile=0.95,skew≈4.13
    (300 + np.arange(100) * 2, "正常"),                               # spread=158.4,pile=0.01,skew=0
])
def test_shape_labels(score, shape):
    """三标签单独/并存/正常:阈值 spread_min=50、pile_max=0.05、skew_max=2"""
    got = shape_stats(score, RULES)
    assert got["shape"] == shape
    assert got["spread"] == pytest.approx(got["q_high"] - got["q_low"], abs=1e-6)


def test_rank_label_golden():
    """排序性:10 箱坏率随分数上升严格递减 → 单调递减;4 箱坏率 [0.8,0.2,0.5,0.1] → 共1箱不单调"""
    score = np.repeat(np.arange(10) * 10, 10)
    y = np.concatenate([[1.0] * (9 - i) + [0.0] * (i + 1) for i in range(10)])
    assert rank_label(y, score, 10) == "单调递减"
    score2 = np.repeat([10, 20, 30, 40], 10)
    y2 = np.concatenate([[1.0] * 8 + [0.0] * 2, [1.0] * 2 + [0.0] * 8,
                         [1.0] * 5 + [0.0] * 5, [1.0] * 1 + [0.0] * 9])
    assert rank_label(y2, score2, 4) == "共1箱不单调"


def test_bin_table_golden():
    """分箱表手算:4 样本 2 箱,边界 [10,25,40];箱1 坏率 1/lift 2,箱2 坏率 0/lift 0"""
    y = np.array([1, 1, 0, 0], dtype=float)
    score = np.array([10, 20, 30, 40], dtype=np.int64)
    assert bin_table(y, score, 2) == [
        {"bin": 1, "range": "[10.0000,25.0000)", "total": 2, "bad": 2,
         "bad_rate": 1.0, "cum_sample_ratio": 0.5, "lift": 2.0},
        {"bin": 2, "range": "[25.0000,40.0000)", "total": 2, "bad": 0,
         "bad_rate": 0.0, "cum_sample_ratio": 1.0, "lift": 0.0},
    ]


def test_dist_stats_round_and_rank():
    """dist_stats=shape_stats 数值(round 6)+rank 标签;键集合固定"""
    y = np.array([1, 1, 0, 0, 1, 0, 0, 0], dtype=float)
    score = np.array([10, 20, 30, 40, 50, 60, 70, 80], dtype=np.int64)
    got = dist_stats(y, score, RULES, 2)
    assert set(got) == {"q_low", "q_high", "spread", "skew", "pile_ratio", "shape", "rank"}
    st = shape_stats(score, RULES)
    for k in ("q_low", "q_high", "spread", "skew", "pile_ratio"):
        assert got[k] == round(st[k], 6)
    assert got["shape"] == st["shape"]
    assert got["rank"] == rank_label(y, score, 2)


#============== rank_trials 超参评价(手算金样本)==============

def _trials():
    """3 行扁平 trials:综合分(oot_ks×1 + test_auc×0.5)=
    trial 3:0.40+0.35=0.75;trial 2:0.35+0.40=0.75;trial 1:0.30+0.45=0.75(overfit)"""
    return [
        {"trial_id": 3, "oot_ks": 0.40, "test_auc": 0.70, "overfit": False, "learning_rate": 0.05},
        {"trial_id": 1, "oot_ks": 0.30, "test_auc": 0.90, "overfit": True, "learning_rate": 0.10},
        {"trial_id": 2, "oot_ks": 0.35, "test_auc": 0.80, "overfit": False, "learning_rate": 0.08},
    ]


def test_rank_trials_weighted_tie_golden():
    """status 前置:Success 组(2,3 并列 0.75 按 trial_id 升序)在前,Fail 组(1,同 0.75)后置;
    top_n=2 取 [2,3],全量 [2,3,1];Fail 行保留;全列纯抽取+status,无综合分列;入参不被修改"""
    trials = _trials()
    rules = [{"metric": "oot_ks", "weight": 1.0}, {"metric": "test_auc", "weight": 0.5}]
    got = rank_trials(trials, rules, 2)
    assert [r["trial_id"] for r in got] == [2, 3]
    assert [r["status"] for r in got] == ["Success", "Success"]
    full = rank_trials(trials, rules, 50)
    assert [r["trial_id"] for r in full] == [2, 3, 1]
    assert [r["status"] for r in full] == ["Success", "Success", "Fail"]
    assert set(got[0]) == {"trial_id", "oot_ks", "test_auc", "overfit", "learning_rate", "status"}
    assert got[0]["learning_rate"] == pytest.approx(0.08, abs=1e-6)
    assert all("status" not in r for r in trials)  # 入参未被污染


def test_rank_trials_fail_higher_score_still_last():
    """交叉用例:Fail 行综合分(0.90+0.475=1.375)严格高于全部 Success 行(0.75/0.60),
    仍后置——status 第一键优先于综合分;top_n=1 只取 Success 组头名,Fail 高分不抢位"""
    trials = [
        {"trial_id": 1, "oot_ks": 0.90, "test_auc": 0.95, "overfit": True},
        {"trial_id": 2, "oot_ks": 0.30, "test_auc": 0.60, "overfit": False},
        {"trial_id": 3, "oot_ks": 0.40, "test_auc": 0.70, "overfit": False},
    ]
    rules = [{"metric": "oot_ks", "weight": 1.0}, {"metric": "test_auc", "weight": 0.5}]
    full = rank_trials(trials, rules, 50)
    assert [r["trial_id"] for r in full] == [3, 2, 1]
    assert [r["status"] for r in full] == ["Success", "Success", "Fail"]
    assert [r["trial_id"] for r in rank_trials(trials, rules, 1)] == [3]


def test_rank_trials_default_single_metric():
    """默认单规则 oot_ks×1 降序:3(0.40) > 2(0.35) > 1(0.30,Fail 后置与分数序一致);top_n 大于行数取全量"""
    got = rank_trials(_trials(), [{"metric": "oot_ks", "weight": 1.0}], 50)
    assert [r["trial_id"] for r in got] == [3, 2, 1]


def test_rank_trials_metric_missing_or_null():
    """排序 metric 列缺失 / 值为 null → BusinessError(退出码 2 语义),不猜默认值"""
    with pytest.raises(BusinessError):
        rank_trials(_trials(), [{"metric": "no_such_metric", "weight": 1.0}], 50)
    trials = _trials()
    trials[1]["oot_ks"] = None
    with pytest.raises(BusinessError):
        rank_trials(trials, [{"metric": "oot_ks", "weight": 1.0}], 50)


def test_score_psi_monthly_golden():
    """手算金样本:3 月×4 样本,psi_bins=2;base 等频边界套两群体,PSI 公式逐序列手算;
    行字段 base/test/base_sample/test_sample/psi,test=被比较月"""
    score = np.arange(1.0, 13.0)
    months = np.array([202511] * 4 + [202512] * 4 + [202601] * 4)
    got = score_psi_monthly(score, months, 2)
    g = {m: score[months == m] for m in (202511, 202512, 202601)}

    def ref(base, act):
        edges = np.quantile(base, [0.0, 0.5, 1.0])

        def cnt(x):
            codes = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, len(edges) - 2)
            return np.bincount(codes, minlength=len(edges) - 1) / len(x)

        cb, ca = np.maximum(cnt(base), 1e-6), np.maximum(cnt(act), 1e-6)
        return float(((cb - ca) * np.log(cb / ca)).sum())

    assert [d["test"] for d in got["adjacent_month"]] == [202512, 202601]
    assert [d["base"] for d in got["adjacent_month"]] == [202511, 202512]
    assert got["adjacent_month"][0]["psi"] == pytest.approx(ref(g[202511], g[202512]), abs=1e-6)
    assert got["adjacent_month"][1]["psi"] == pytest.approx(ref(g[202512], g[202601]), abs=1e-6)
    assert [d["test"] for d in got["vs_first_month"]] == [202512, 202601]
    assert all(d["base"] == 202511 for d in got["vs_first_month"])
    assert got["vs_first_month"][1]["psi"] == pytest.approx(ref(g[202511], g[202601]), abs=1e-6)
    assert [d["test"] for d in got["vs_last_month"]] == [202511, 202512]
    assert all(d["base"] == 202601 for d in got["vs_last_month"])
    assert got["vs_last_month"][0]["psi"] == pytest.approx(ref(g[202601], g[202511]), abs=1e-6)
    for rows in got.values():
        for d in rows:
            assert list(d) == ["base", "test", "base_sample", "test_sample", "psi"]
            assert d["base_sample"] == 4 and d["test_sample"] == 4


def test_score_psi_monthly_single_month():
    """单月:三序列为空"""
    got = score_psi_monthly(np.arange(8.0), np.full(8, 202511), 5)
    assert got == {"adjacent_month": [], "vs_first_month": [], "vs_last_month": []}


def test_dist_plot_data_golden():
    """等宽直方图=np.histogram 口径;kde=gaussian_kde 100 点网格,缩放至计数量纲"""
    s = np.array([0.0, 1.0, 1.0, 2.0, 3.0, 3.0, 3.0, 4.0])
    got = dist_plot_data(s, 4)
    counts, edges = np.histogram(s, bins=4)
    assert got["edges"] == pytest.approx(edges.tolist())
    assert got["counts"] == counts.tolist()
    assert sum(got["counts"]) == len(s)
    grid = np.linspace(0.0, 4.0, 100)
    ref = gaussian_kde(s)(grid) * len(s) * (4.0 / 4)
    assert got["kde_x"] == pytest.approx(grid.tolist())
    assert got["kde_y"] == pytest.approx(ref.tolist(), abs=1e-9)


def test_dist_plot_data_constant():
    """score 单一唯一值:kde_x/kde_y 置 null,直方图正常"""
    got = dist_plot_data(np.full(6, 300.0), 20)
    assert got["kde_x"] is None and got["kde_y"] is None
    assert sum(got["counts"]) == 6