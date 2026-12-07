# -*- coding: utf-8 -*-
# tools/bayes_search.py — 贝叶斯寻参(bayes_search),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 划分:base_data 行 sklearn train_test_split(test_size=data.model_split.test_size, random_state=trial 采样值)→train/test
# random_state 为 search_space 维度,同值两用:划分洗牌种子 + 该 trial LightGBM seed;与 TPE_seed 不联动
# test_data→oot 仅报告,不入目标函数、不早停;lgb.train 以 test 集早停,best_iteration 预测概率转 score 算指标
# KS/AUC/LIFT/PSI 统一在 score 上计算,分布形态/排序性判断列入 trials(见 AGENT/modeling_agent.md「score 口径」)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import lightgbm as lgb
import numpy as np
import optuna
from sklearn.model_selection import train_test_split

from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.binning import apply_bins, equal_freq_bins
from common.eval_tables import metric_cols, rank_label, shape_stats
from common.metrics import psi
from common.score import calc_score
from common.stats_io import load_wide

STEP = "bayes_search"
TOOL = "tools/bayes_search.py"

# sklearn 风格参数名 → LightGBM 原生参数名(random_state 同值作 seed)
ALIAS = {"reg_alpha": "lambda_l1", "reg_lambda": "lambda_l2",
         "min_child_samples": "min_data_in_leaf", "random_state": "seed"}
FIXED = {"objective": "binary", "metric": "auc", "verbosity": -1,
         "num_threads": 1, "n_jobs": 1, "deterministic": True}


def _need(container, key, path):
    """缺参 → missing_param(AGENT/modeling_agent.md「缺参引导」)"""
    if not isinstance(container, dict) or key not in container:
        raise BusinessError(f"缺少 {path} 参数", f"在 run config 补全 {path} 后重跑本步", code="missing_param")
    return container[key]


def _pos_int(v, path):
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise BusinessError(f"{path} 非法:{v!r},须为正整数", f"修正 run config 的 {path} 后重跑本步", code="invalid_param")
    return v


def _score_cfg(cfg):
    """score 段校验:expn>0、intv 任意数值、0<eps<0.5(model_train 复用)"""
    scfg = _need(cfg, "score", "score")
    expn = _need(scfg, "expn", "score.expn")
    if isinstance(expn, bool) or not isinstance(expn, (int, float)) or expn <= 0:
        raise BusinessError(f"score.expn 非法:{expn!r},须为正数值",
                            "修正 run config 的 score.expn 后重跑本步", code="invalid_param")
    intv = _need(scfg, "intv", "score.intv")
    if isinstance(intv, bool) or not isinstance(intv, (int, float)):
        raise BusinessError(f"score.intv 非法:{intv!r},须为数值",
                            "修正 run config 的 score.intv 后重跑本步", code="invalid_param")
    eps = _need(scfg, "eps", "score.eps")
    if isinstance(eps, bool) or not isinstance(eps, (int, float)) or not 0 < eps < 0.5:
        raise BusinessError(f"score.eps 非法:{eps!r},须在 (0,0.5) 内",
                            "修正 run config 的 score.eps 后重跑本步", code="invalid_param")
    return {"expn": float(expn), "intv": float(intv), "eps": float(eps)}


def _shape_cfg(cfg):
    """shape_rules 段校验:0<q_low<q_high<1、spread_min≥0、0<pile_max<1、skew_max≥0(model_train 复用)"""
    rcfg = _need(cfg, "shape_rules", "shape_rules")
    q_low = _need(rcfg, "q_low", "shape_rules.q_low")
    q_high = _need(rcfg, "q_high", "shape_rules.q_high")
    for name, v in (("q_low", q_low), ("q_high", q_high)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < 1:
            raise BusinessError(f"shape_rules.{name} 非法:{v!r},须在 (0,1) 内",
                                f"修正 run config 的 shape_rules.{name} 后重跑本步", code="invalid_param")
    if q_low >= q_high:
        raise BusinessError(f"shape_rules.q_low 须小于 q_high:{q_low!r} >= {q_high!r}",
                            "修正 run config 的 shape_rules.q_low/q_high 后重跑本步", code="invalid_param")
    spread_min = _need(rcfg, "spread_min", "shape_rules.spread_min")
    if isinstance(spread_min, bool) or not isinstance(spread_min, (int, float)) or spread_min < 0:
        raise BusinessError(f"shape_rules.spread_min 非法:{spread_min!r},须为非负数值",
                            "修正 run config 的 shape_rules.spread_min 后重跑本步", code="invalid_param")
    pile_max = _need(rcfg, "pile_max", "shape_rules.pile_max")
    if isinstance(pile_max, bool) or not isinstance(pile_max, (int, float)) or not 0 < pile_max < 1:
        raise BusinessError(f"shape_rules.pile_max 非法:{pile_max!r},须在 (0,1) 内",
                            "修正 run config 的 shape_rules.pile_max 后重跑本步", code="invalid_param")
    skew_max = _need(rcfg, "skew_max", "shape_rules.skew_max")
    if isinstance(skew_max, bool) or not isinstance(skew_max, (int, float)) or skew_max < 0:
        raise BusinessError(f"shape_rules.skew_max 非法:{skew_max!r},须为非负数值",
                            "修正 run config 的 shape_rules.skew_max 后重跑本步", code="invalid_param")
    return {"q_low": float(q_low), "q_high": float(q_high), "spread_min": float(spread_min),
            "pile_max": float(pile_max), "skew_max": float(skew_max)}


def _params(cfg):
    """search 段与 data.model_split/score/shape_rules/binning 校验,失败落 errors/ 退出码 2"""
    scfg = _need(cfg, "search", "search")
    n_trials = _pos_int(_need(scfg, "n_trials", "search.n_trials"), "search.n_trials")
    objective = _need(scfg, "objective", "search.objective")
    if not isinstance(objective, str) or not objective.strip():
        raise BusinessError(f"search.objective 非法:{objective!r},须为非空字符串表达式",
                            "修正 run config 的 search.objective 后重跑本步", code="invalid_param")
    gap = _need(scfg, "auc_gap_max", "search.auc_gap_max")
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or gap < 0:
        raise BusinessError(f"search.auc_gap_max 非法:{gap!r},须为非负数值",
                            "修正 run config 的 search.auc_gap_max 后重跑本步", code="invalid_param")
    tpe_seed = _need(scfg, "TPE_seed", "search.TPE_seed")
    if isinstance(tpe_seed, bool) or not isinstance(tpe_seed, int):
        raise BusinessError(f"search.TPE_seed 非法:{tpe_seed!r},须为整数",
                            "修正 run config 的 search.TPE_seed 后重跑本步", code="invalid_param")
    n_rounds = _pos_int(_need(scfg, "num_boost_round", "search.num_boost_round"), "search.num_boost_round")
    esr = _pos_int(_need(scfg, "early_stopping_rounds", "search.early_stopping_rounds"), "search.early_stopping_rounds")
    points = _need(scfg, "lift_points", "search.lift_points")
    if (not isinstance(points, list) or not points
            or any(isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 < p < 1 for p in points)):
        raise BusinessError(f"search.lift_points 非法:{points!r},须为非空列表且各值在 (0,1) 内",
                            "修正 run config 的 search.lift_points 后重跑本步", code="invalid_param")
    space = _need(scfg, "search_space", "search.search_space")
    if not isinstance(space, dict) or not space:
        raise BusinessError(f"search.search_space 非法:{space!r},须为非空 dict",
                            "修正 run config 的 search.search_space 后重跑本步", code="invalid_param")
    if "random_state" not in space:
        raise BusinessError("缺少 search.search_space.random_state 参数",
                            "在 run config 的 search.search_space 补全 random_state 维度后重跑本步", code="missing_param")
    for name, spec in space.items():
        path = f"search.search_space.{name}"
        if (not isinstance(spec, (list, tuple)) or len(spec) != 3
                or spec[2] not in ("int", "log", "uniform")
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in spec[:2])
                or spec[0] > spec[1]
                or (spec[2] == "int" and any(not isinstance(v, int) for v in spec[:2]))
                or (spec[2] == "log" and spec[0] <= 0)):
            raise BusinessError(f"{path} 非法:{spec!r},须为 [lo,hi,尺度],尺度 int/log/uniform,lo<=hi,log 尺度 lo>0",
                                f"修正 run config 的 {path} 后重跑本步", code="invalid_param")
    msplit = _need(cfg.get("data"), "model_split", "data.model_split")
    ts = _need(msplit, "test_size", "data.model_split.test_size")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not 0 < ts < 1:
        raise BusinessError(f"data.model_split.test_size 非法:{ts!r},须在 (0,1) 内",
                            "修正 run config 的 data.model_split.test_size 后重跑本步", code="invalid_param")
    psi_bins = _pos_int(_need(cfg.get("binning"), "psi_bins", "binning.psi_bins"), "binning.psi_bins")
    eval_bins = _pos_int(_need(cfg.get("binning"), "eval_bins", "binning.eval_bins"), "binning.eval_bins")
    return {"n_trials": n_trials, "objective": objective, "auc_gap_max": float(gap), "TPE_seed": tpe_seed,
            "num_boost_round": n_rounds, "early_stopping_rounds": esr, "lift_points": points,
            "search_space": space, "test_size": float(ts), "psi_bins": psi_bins, "eval_bins": eval_bins,
            "score": _score_cfg(cfg), "shape_rules": _shape_cfg(cfg)}


def train_trial(params, X_base, y_base, p):
    """单 trial 训练(bayes_search 与 shap_contrib_analysis 共用,口径完全一致,不重写):
    random_state=params 值划分 base_data → train/test,test 早停;
    返回 (booster, best_iteration, idx_tr, idx_te)"""
    rs = params["random_state"]  # 同值两用:划分洗牌种子 + 该 trial LightGBM seed
    idx_tr, idx_te = train_test_split(np.arange(len(y_base)), test_size=p["test_size"], random_state=rs)
    y_tr, y_te = y_base[idx_tr], y_base[idx_te]
    if len(y_tr) == 0 or len(y_te) == 0 or len(np.unique(y_tr)) < 2 or len(np.unique(y_te)) < 2:
        raise InvalidDataError(f"random_state={rs} 划分后 train 或 test 空集/标签单一类别",
                               "核对 base_data 样本量与标签分布后重跑本步")
    lgb_params = {ALIAS.get(k, k): v for k, v in params.items()}
    lgb_params.update(FIXED)
    dtrain = lgb.Dataset(X_base.iloc[idx_tr], label=y_tr)
    dtest = lgb.Dataset(X_base.iloc[idx_te], label=y_te, reference=dtrain)
    booster = lgb.train(lgb_params, dtrain, num_boost_round=p["num_boost_round"],
                        valid_sets=[dtest], callbacks=[lgb.early_stopping(p["early_stopping_rounds"], verbose=False)])
    return booster, booster.best_iteration, idx_tr, idx_te


def bayes_search(cfg, run_id):
    """Optuna TPE 寻参:train 训练 / test 早停与选参 / oot 仅报告。
    trials 为全部 n_trials 行扁平 dict(可直接 DataFrame):参数列+入模变量数+树数+KS/AUC/LIFT/PSI+形态/排序判断列+目标值。
    返回 (results, summary)"""
    p = _params(cfg)
    feats = read_latest(run_id, "final_var_select")["results"]["selected"]
    if not feats:
        raise BusinessError("指标终筛(final_var_select)保留清单为空,无可入模特征",
                            "调整筛选规则重跑指标终筛(final_var_select)后再重跑本步", code="business_error")
    wide = load_wide(run_id)
    for f in feats:
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑贝叶斯寻参(bayes_search)")
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    is_base = (wide["split"] == "base_data").to_numpy()  # train+test 来源
    is_oot = (wide["split"] == "test_data").to_numpy()   # oot 仅报告
    X_base = wide.loc[is_base, feats]
    y_base = y[is_base]
    if len(y_base) == 0 or len(np.unique(y_base)) < 2:
        raise InvalidDataError("base_data 空集或标签单一类别,无法划分 train/test",
                               "核对宽表连接(data_join)的 split 列与标签后重跑本步")
    X_oot = wide.loc[is_oot, feats]
    y_oot = y[is_oot]
    oot_ok = len(y_oot) > 0 and len(np.unique(y_oot)) >= 2
    space = p["search_space"]
    rows = []

    def objective(trial):
        params = {}
        for name, (lo, hi, scale) in space.items():
            if scale == "int":
                params[name] = trial.suggest_int(name, lo, hi)
            elif scale == "log":
                params[name] = trial.suggest_float(name, lo, hi, log=True)
            else:
                params[name] = trial.suggest_float(name, lo, hi)
        booster, best_it, idx_tr, idx_te = train_trial(params, X_base, y_base, p)
        y_tr, y_te = y_base[idx_tr], y_base[idx_te]
        X_tr, X_te = X_base.iloc[idx_tr], X_base.iloc[idx_te]
        gains = booster.feature_importance(importance_type="gain", iteration=best_it)
        row = {"trial_id": trial.number, **params,
               "importance_features": int((gains > 0).sum()), "n_trees": int(best_it)}
        splits = [("train", X_tr, y_tr), ("test", X_te, y_te)]
        if oot_ok:
            splits.append(("oot", X_oot, y_oot))
        scores = {}
        for split, X, yy in splits:
            pred = booster.predict(X, num_iteration=best_it)
            score = calc_score(pred, **p["score"])
            scores[split] = score
            for col, v in metric_cols(yy, score, p["lift_points"]).items():
                row[f"{split}_{col}"] = v
            row[f"{split}_shape"] = shape_stats(score, p["shape_rules"])["shape"]
            row[f"{split}_rank"] = rank_label(yy, score, p["eval_bins"])
        if not oot_ok:
            row["oot_ks"] = None
            row["oot_auc"] = None
            for pt in p["lift_points"]:
                row[f"oot_lift_{int(round(pt * 100))}pct"] = None
            row["oot_shape"] = None
            row["oot_rank"] = None
        # 分数 PSI:train 分数等频边界套各群体,逐箱计数(expected=前者)
        edges = equal_freq_bins(scores["train"], p["psi_bins"])
        k = len(edges) - 1
        counts = {s: np.bincount(apply_bins(v, edges), minlength=k) for s, v in scores.items()}
        row["psi_train_test"] = psi(counts["train"], counts["test"])
        row["psi_train_oot"] = psi(counts["train"], counts["oot"]) if oot_ok else None
        row["psi_test_oot"] = psi(counts["test"], counts["oot"]) if oot_ok else None
        value = float(eval(p["objective"], {"__builtins__": {}}, dict(row)))
        overfit = abs(row["train_auc"] - row["test_auc"]) > p["auc_gap_max"]
        if overfit:
            value -= 1.0  # 过拟合惩罚
        row["objective_value"] = value
        row["overfit"] = overfit
        rows.append(row)
        return value

    optuna.logging.set_verbosity(optuna.logging.WARNING)  # stdout 只留一行状态(协议 4.3)
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=p["TPE_seed"]))
    study.optimize(objective, n_trials=p["n_trials"])
    rows.sort(key=lambda r: -r["objective_value"])  # stable,并列保持 trial 序,确定性
    best = rows[0]
    results = {"features": feats, "best_params": {k: best[k] for k in space}, "trials": rows,
               "study": {"n_trials": p["n_trials"], "objective": p["objective"], "TPE_seed": p["TPE_seed"],
                         "best_trial_id": best["trial_id"], "best_value": best["objective_value"]}}
    if not oot_ok:
        results["warning"] = "oot 空集或标签单一类别,oot 指标/含 oot 的 PSI/oot_shape/oot_rank 置 null"
    summary = {"features": len(feats), "n_trials": p["n_trials"],
               "best_trial_id": best["trial_id"], "best_value": best["objective_value"]}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, bayes_search,
             param_keys=["search.n_trials", "search.objective", "search.auc_gap_max", "search.TPE_seed",
                         "search.search_space", "search.num_boost_round", "search.early_stopping_rounds",
                         "search.lift_points", "data.model_split", "score", "shape_rules",
                         "binning.eval_bins", "binning.psi_bins"])