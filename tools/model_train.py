# -*- coding: utf-8 -*-
# tools/model_train.py — 正式建模评估(model_train_eval),口径见 AGENT/modeling_agent.md「步骤详细口径」
# 训练口径与贝叶斯寻参(bayes_search)完全一致:base_data 行 train_test_split(random_state=chosen_params 值)→train/test
# test_data→oot 仅报告;lgb.train 以 test 集早停,best_iteration 预测算指标
# 裁决(2026-12-04):训练后 booster.save_model 落 models/{run_id}_model.txt,信封登记 model_path,交模型登记保存校验(model_save)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

import lightgbm as lgb
import numpy as np
from sklearn.model_selection import train_test_split

from bayes_search import ALIAS, FIXED, _lift, _need, _pos_int  # 复用寻参的别名/固定参数/LIFT/校验,不重复造轮子
from common.artifact import BusinessError, InvalidDataError, cli_main, read_latest
from common.binning import apply_bins, equal_freq_bins
from common.metrics import auc, ks, psi
from common.stats_io import load_wide

STEP = "model_train_eval"
TOOL = "tools/model_train.py"


def _params(cfg):
    """训练/评估所需 config 键校验,失败落 errors/ 退出码 2"""
    scfg = _need(cfg, "search", "search")
    n_rounds = _pos_int(_need(scfg, "num_boost_round", "search.num_boost_round"), "search.num_boost_round")
    esr = _pos_int(_need(scfg, "early_stopping_rounds", "search.early_stopping_rounds"), "search.early_stopping_rounds")
    points = _need(scfg, "lift_points", "search.lift_points")
    if (not isinstance(points, list) or not points
            or any(isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 < p < 1 for p in points)):
        raise BusinessError(f"search.lift_points 非法:{points!r},须为非空列表且各值在 (0,1) 内",
                            "修正 run config 的 search.lift_points 后重跑本步", code="invalid_param")
    msplit = _need(cfg.get("data"), "model_split", "data.model_split")
    ts = _need(msplit, "test_size", "data.model_split.test_size")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not 0 < ts < 1:
        raise BusinessError(f"data.model_split.test_size 非法:{ts!r},须在 (0,1) 内",
                            "修正 run config 的 data.model_split.test_size 后重跑本步", code="invalid_param")
    eval_bins = _pos_int(_need(cfg.get("binning"), "eval_bins", "binning.eval_bins"), "binning.eval_bins")
    psi_bins = _pos_int(_need(cfg.get("binning"), "psi_bins", "binning.psi_bins"), "binning.psi_bins")
    return {"num_boost_round": n_rounds, "early_stopping_rounds": esr, "lift_points": points,
            "test_size": float(ts), "eval_bins": eval_bins, "psi_bins": psi_bins}


def _bin_table(y_oot, score, n_bins):
    """oot 分数自身等频 n_bins 箱:箱号/区间/样本/坏数/坏率/累计占比/lift(坏率/整体坏率)"""
    edges = equal_freq_bins(score, n_bins)
    codes = apply_bins(score, edges)
    overall = float(y_oot.mean())
    rows, cum = [], 0
    for i in range(len(edges) - 1):
        mask = codes == i
        total, bad = int(mask.sum()), int(y_oot[mask].sum())
        cum += total
        bad_rate = bad / total if total else 0.0
        rows.append({"bin": i + 1, "range": f"[{edges[i]:.4f},{edges[i + 1]:.4f})",
                     "total": total, "bad": bad, "bad_rate": round(bad_rate, 6),
                     "cum_sample_ratio": round(cum / len(y_oot), 6),
                     "lift": round(bad_rate / overall, 6)})
    return rows


def model_train(cfg, run_id):
    """用超参挑选(hyperparam_choose)用户确认的参数训练评估,指标口径对齐寻参 trials 行。
    训练后保存 models/{run_id}_model.txt(num_iteration=best_iteration),信封登记 model_path。
    返回 (results, summary)"""
    p = _params(cfg)
    chosen_env = read_latest(run_id, "hyperparam_choose")["results"]
    params = _need(chosen_env, "chosen_params", "hyperparam_choose.chosen_params")
    if not isinstance(params, dict) or not params:
        raise BusinessError(f"hyperparam_choose.chosen_params 非法:{params!r},须为非空 dict",
                            "重跑超参挑选(hyperparam_choose)并经用户确认后重跑本步", code="invalid_param")
    if "random_state" not in params:
        raise BusinessError("缺少 chosen_params.random_state 参数",
                            "在超参挑选(hyperparam_choose)确认含 random_state 的参数组后重跑本步", code="missing_param")
    feats = read_latest(run_id, "final_var_select")["results"]["selected"]
    if not feats:
        raise BusinessError("指标终筛(final_var_select)保留清单为空,无可入模特征",
                            "调整筛选规则重跑指标终筛(final_var_select)后再重跑本步", code="business_error")
    wide = load_wide(run_id)
    for f in feats:
        if f not in wide.columns:
            raise InvalidDataError(f"指标列 {f} 在宽表缺失",
                                   "核对列角色表与宽表连接(data_join)产物后重跑正式建模评估(model_train_eval)")
    y = wide[cfg["data"]["target_col"]].to_numpy(dtype=float)
    is_base = (wide["split"] == "base_data").to_numpy()
    is_oot = (wide["split"] == "test_data").to_numpy()
    X_base = wide.loc[is_base, feats]
    y_base = y[is_base]
    if len(y_base) == 0 or len(np.unique(y_base)) < 2:
        raise InvalidDataError("base_data 空集或标签单一类别,无法划分 train/test",
                               "核对宽表连接(data_join)的 split 列与标签后重跑本步")
    X_oot = wide.loc[is_oot, feats]
    y_oot = y[is_oot]
    oot_ok = len(y_oot) > 0 and len(np.unique(y_oot)) >= 2
    rs = params["random_state"]
    idx_tr, idx_te = train_test_split(np.arange(len(y_base)), test_size=p["test_size"], random_state=rs)
    y_tr, y_te = y_base[idx_tr], y_base[idx_te]
    if len(y_tr) == 0 or len(y_te) == 0 or len(np.unique(y_tr)) < 2 or len(np.unique(y_te)) < 2:
        raise InvalidDataError(f"random_state={rs} 划分后 train 或 test 空集/标签单一类别",
                               "核对 base_data 样本量与标签分布后重跑本步")
    X_tr, X_te = X_base.iloc[idx_tr], X_base.iloc[idx_te]
    lgb_params = {ALIAS.get(k, k): v for k, v in params.items()}
    lgb_params.update(FIXED)
    dtrain = lgb.Dataset(X_tr, label=y_tr)
    dtest = lgb.Dataset(X_te, label=y_te, reference=dtrain)
    booster = lgb.train(lgb_params, dtrain, num_boost_round=p["num_boost_round"],
                        valid_sets=[dtest], callbacks=[lgb.early_stopping(p["early_stopping_rounds"], verbose=False)])
    best_it = booster.best_iteration
    # 模型落盘(A 案):num_iteration=best_iteration,交模型登记保存校验(model_save)校验
    model_path = Path("models") / f"{run_id}_model.txt"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(model_path), num_iteration=best_it)
    # 指标扁平行:口径与 bayes_search trials 行一致(去掉 trial_id/objective_value/overfit)
    gains = booster.feature_importance(importance_type="gain", iteration=best_it)
    metrics = {"importance_features": int((gains > 0).sum()), "n_trees": int(best_it)}
    splits = [("train", X_tr, y_tr), ("test", X_te, y_te)]
    if oot_ok:
        splits.append(("oot", X_oot, y_oot))
    scores = {}
    for split, X, yy in splits:
        pred = booster.predict(X, num_iteration=best_it)
        scores[split] = pred
        metrics[f"{split}_ks"] = ks(yy, pred)
        metrics[f"{split}_auc"] = auc(yy, pred)
        for pct, v in _lift(yy, pred, p["lift_points"]).items():
            metrics[f"{split}_lift_{pct}"] = v
    if not oot_ok:
        metrics["oot_ks"] = None
        metrics["oot_auc"] = None
        for pt in p["lift_points"]:
            metrics[f"oot_lift_{int(round(pt * 100))}pct"] = None
    edges = equal_freq_bins(scores["train"], p["psi_bins"])
    k = len(edges) - 1
    counts = {s: np.bincount(apply_bins(v, edges), minlength=k) for s, v in scores.items()}
    metrics["psi_train_test"] = psi(counts["train"], counts["test"])
    metrics["psi_train_oot"] = psi(counts["train"], counts["oot"]) if oot_ok else None
    metrics["psi_test_oot"] = psi(counts["test"], counts["oot"]) if oot_ok else None
    # oot 等频分箱表与模型分数 PSI(base 全体分数 vs oot);oot 不可用时置 null
    if oot_ok:
        oot_bin_table = _bin_table(y_oot, scores["oot"], p["eval_bins"])
        base_score = booster.predict(X_base, num_iteration=best_it)
        edges_b = equal_freq_bins(base_score, p["psi_bins"])
        kb = len(edges_b) - 1
        score_psi = psi(np.bincount(apply_bins(base_score, edges_b), minlength=kb),
                        np.bincount(apply_bins(scores["oot"], edges_b), minlength=kb))
    else:
        oot_bin_table, score_psi = None, None
    results = {"chosen_params": params, "features": feats, "metrics": metrics,
               "model_path": str(model_path), "oot_bin_table": oot_bin_table, "score_psi": score_psi}
    if not oot_ok:
        results["warning"] = "oot 空集或标签单一类别,oot 指标/含 oot 的 PSI/oot_bin_table/score_psi 置 null"
    summary = {"oot_auc": metrics["oot_auc"], "oot_ks": metrics["oot_ks"],
               "score_psi": score_psi, "oot_rows": int(len(y_oot))}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, model_train,
             param_keys=["search.num_boost_round", "search.early_stopping_rounds", "search.lift_points",
                         "data.model_split", "binning.eval_bins", "binning.psi_bins"])