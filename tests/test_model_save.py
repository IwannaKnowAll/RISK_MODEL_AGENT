# -*- coding: utf-8 -*-
# tests/test_model_save.py — L1 金样本:模型登记保存校验(model_save)真实实现 tools/model_save.py
# 裁决(2026-12-04,A 案):模型文件由 model_train_eval 落盘,本步校验文件存在+可加载+特征名与 selected 一致
# 金样本为手工训练的小模型(AGENTS.md 8.2 合成数据),预置上游信封后校验登记
import json
import subprocess
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest

from conftest import ROOT, RUN
from model_save import model_save
from common.artifact import BusinessError

FEATS = ["f_signal", "f_noise"]
MODEL_REL = f"runs/{RUN}/models/{RUN}_model.txt"


def _make_model(sandbox):
    """手工训练小模型落 runs/{RUN}/models/{RUN}_model.txt,返回落盘路径"""
    rng = np.random.default_rng(42)
    y = np.tile([0, 1], 20)
    X = pd.DataFrame({"f_signal": y * 10 + rng.normal(scale=1.5, size=40),
                      "f_noise": rng.normal(size=40)})
    booster = lgb.train({"objective": "binary", "num_leaves": 4, "verbosity": -1,
                         "num_threads": 1, "deterministic": True},
                        lgb.Dataset(X, label=y.astype(float)), num_boost_round=5)
    path = sandbox / MODEL_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(path))
    return path


def _setup(sandbox, envelope, selected=None, model_path=MODEL_REL):
    """预置正式建模评估(model_train_eval)与指标终筛(final_var_select)信封"""
    envelope("model_train_eval", {"model_path": model_path})
    envelope("final_var_select", {"selected": FEATS if selected is None else selected})


def test_success(sandbox, envelope):
    """校验通过:results/summary 登记 model_path,模型文件内容不被改动"""
    path = _make_model(sandbox)
    before = path.read_bytes()
    _setup(sandbox, envelope)
    results, summary = model_save({}, RUN)
    assert results == {"model_path": MODEL_REL}
    assert summary == {"model_path": MODEL_REL}
    assert path.read_bytes() == before


def test_model_path_missing(sandbox, envelope):
    """上游信封缺 model_path → business_error"""
    _make_model(sandbox)
    envelope("model_train_eval", {})
    envelope("final_var_select", {"selected": FEATS})
    with pytest.raises(BusinessError, match="model_path"):
        model_save({}, RUN)


def test_file_missing(sandbox, envelope):
    """模型文件不存在 → business_error"""
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError, match="不存在"):
        model_save({}, RUN)


def test_file_corrupt(sandbox, envelope):
    """模型文件损坏无法加载 → business_error"""
    path = sandbox / MODEL_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("不是合法的 LightGBM 模型文件", encoding="utf-8")
    _setup(sandbox, envelope)
    with pytest.raises(BusinessError, match="无法加载"):
        model_save({}, RUN)


def test_feature_mismatch(sandbox, envelope):
    """模型特征名与 final_var_select selected 不一致 → business_error"""
    _make_model(sandbox)
    _setup(sandbox, envelope, selected=["f_signal"])
    with pytest.raises(BusinessError, match="不一致"):
        model_save({}, RUN)


def test_upstream_missing(sandbox):
    """model_train_eval 信封缺失 → BusinessError"""
    with pytest.raises(BusinessError, match="model_train_eval"):
        model_save({}, RUN)


def test_final_var_select_missing(sandbox, envelope):
    """final_var_select 信封缺失 → BusinessError"""
    _make_model(sandbox)
    envelope("model_train_eval", {"model_path": MODEL_REL})
    with pytest.raises(BusinessError, match="final_var_select"):
        model_save({}, RUN)


def test_idempotent_rerun(sandbox, envelope):
    """幂等:同输入连续执行两次,results/summary 一致,模型文件字节不变"""
    path = _make_model(sandbox)
    _setup(sandbox, envelope)
    r1, s1 = model_save({}, RUN)
    before = path.read_bytes()
    r2, s2 = model_save({}, RUN)
    assert (r1, s1) == (r2, s2)
    assert path.read_bytes() == before


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "model_save.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=60)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,信封 step/tool/params(本步零 config 键)/summary 合法"""
    _make_model(sandbox)
    _setup(sandbox, envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 0
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"runs/{RUN}/artifacts/{RUN}_model_save.json"
    assert s["summary"] == {"model_path": MODEL_REL}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "model_save" and env["tool"] == "tools/model_save.py"
    assert env["params"] == {} and env["results"] == {"model_path": MODEL_REL}


def test_cli_business_error(sandbox, envelope, cfg):
    """CLI 模型文件不存在:exit 2,失败信封落 errors/,code=business_error"""
    _setup(sandbox, envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"runs/{RUN}/errors/{RUN}_model_save.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}