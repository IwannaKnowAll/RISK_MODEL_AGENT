# -*- coding: utf-8 -*-
# tests/test_hyperparam_choose.py — 超参挑选(hyperparam_choose)真实实现单测
# 口径见 AGENT/modeling_agent.md「超参评价规则」;沙箱信封预置,协议 4.5 单行 JSON 直返
import json
from pathlib import Path

from agents.modeling_agent import ModelingAgent
from conftest import RUN

SORT_RULES = [{"metric": "oot_ks", "weight": 1.0}]
SEARCH_SPACE = {"learning_rate": [0.01, 0.3, "log"], "num_leaves": [2, 64, "int"]}


def _cfg(cfg, **overrides):
    """run 级 config:排序规则/TOP N/搜索空间,可覆盖"""
    base = {"params_sort_rules": SORT_RULES, "top_n_trials": 50,
            "search": {"search_space": SEARCH_SPACE}}
    base.update(overrides)
    return cfg(**base)


def _trials():
    """3 行扁平 trials:oot_ks 降序应为 trial 3 > 2 > 1;trial 1 overfit"""
    return [
        {"trial_id": 1, "learning_rate": 0.10, "num_leaves": 8, "oot_ks": 0.30, "overfit": True},
        {"trial_id": 2, "learning_rate": 0.08, "num_leaves": 4, "oot_ks": 0.35, "overfit": False},
        {"trial_id": 3, "learning_rate": 0.05, "num_leaves": 16, "oot_ks": 0.40, "overfit": False},
    ]


def _call(cfg_path):
    """预置寻参信封并直调 function Agent,返回解析后的状态行"""
    return json.loads(ModelingAgent().call({"step": "hyperparam_choose", "run_id": RUN, "config": cfg_path}))


def test_choose_success_default_first(sandbox, cfg, envelope):
    """成功通路:候选=全列+status 按 oot_ks 降序;chosen=第 1 名参数列(search_space 键),
    user_confirmed=false;summary 计 n_fail;信封落 artifacts/"""
    cfg_path = _cfg(cfg)
    envelope("bayes_search", {"trials": _trials()})
    r = _call(cfg_path)
    assert r["status"] == "success" and r["exit_code"] == 0
    env = json.loads(Path(r["out"]).read_text(encoding="utf-8"))
    res = env["results"]
    assert [c["trial_id"] for c in res["candidates"]] == [3, 2, 1]
    assert [c["status"] for c in res["candidates"]] == ["Success", "Success", "Fail"]
    assert res["chosen_params"] == {"learning_rate": 0.05, "num_leaves": 16}
    assert res["trial_id"] == 3 and res["chosen_by"] == "user" and res["user_confirmed"] is False
    assert res["sort_rules"] == SORT_RULES
    assert r["summary"] == {"trial_id": 3, "n_candidates": 3, "n_fail": 1}
    assert Path(r["out"]).parent.name == "artifacts"


def test_choose_top_n(sandbox, cfg, envelope):
    """top_n_trials=2:候选截断为排序前 2 行"""
    cfg_path = _cfg(cfg, top_n_trials=2)
    envelope("bayes_search", {"trials": _trials()})
    r = _call(cfg_path)
    env = json.loads(Path(r["out"]).read_text(encoding="utf-8"))
    assert [c["trial_id"] for c in env["results"]["candidates"]] == [3, 2]
    assert r["summary"]["n_candidates"] == 2


def test_choose_upstream_missing(sandbox, cfg):
    """寻参信封缺失 → error/exit_code 2,失败信封落 errors/(协议 4.5)"""
    r = _call(_cfg(cfg))
    assert r["status"] == "error" and r["exit_code"] == 2
    assert Path(r["out"]).parent.name == "errors"
    env = json.loads(Path(r["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error"
    assert env["results"] == {}


def test_choose_metric_null(sandbox, cfg, envelope):
    """排序 metric 列值为 null → business_error/exit_code 2,落 errors/,不猜默认值"""
    trials = _trials()
    trials[0]["oot_ks"] = None
    envelope("bayes_search", {"trials": trials})
    r = _call(_cfg(cfg))
    assert r["status"] == "error" and r["exit_code"] == 2
    env = json.loads(Path(r["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error"
    assert "oot_ks" in env["error"]["message"]