# -*- coding: utf-8 -*-
# tests/stress_run.py — 链路压测独立脚本(pytest 不收集,文件名非 test_ 前缀)
# 用法:python tests/stress_run.py [--rows 200000] [--seed 42] [--n-trials 20]
# 真实全 19 步(mock_mode=false),逐步计时 + 峰值内存,结果打印 Markdown 表供登记 确定性节点list.md;
# 全程落临时沙箱目录,成功即清理,不留 .log。LLM 节点以桩替换,零真实网络。
import argparse
import json
import os
import resource
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from qwen_agent.tools.base import TOOL_REGISTRY  # noqa: E402

from agents import llm_client  # noqa: E402
from agents.scheduler import WORKFLOW, locate_next  # noqa: E402


def _peak_mb():
    """当前峰值内存(MB):本进程与子进程(工具 CLI)取大;macOS ru_maxrss 单位为字节。
    子进程值为历史所有子进程的最大单进程峰值,随步骤单调不降"""
    me = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return max(me, child) / 1024 / 1024


def _read_env(run_id, step):
    return json.loads((Path("runs") / run_id / "artifacts" / f"{run_id}_{step}.json").read_text(encoding="utf-8"))


def _confirm(run_id, step, **extra):
    p = Path("runs") / run_id / "artifacts" / f"{run_id}_{step}.json"
    env = json.loads(p.read_text(encoding="utf-8"))
    env["results"]["user_confirmed"] = True
    env["results"].update(extra)
    p.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=200000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-trials", type=int, default=20)
    args = parser.parse_args()

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    cfg_rel = f"runs/{run_id}/config.json"
    workdir = tempfile.mkdtemp(prefix=f"stress_{run_id}_")
    os.chdir(workdir)
    Path(cfg_rel).parent.mkdir(parents=True)

    # LLM 桩:cust_no → test_id;清洗/初筛/终筛前置分析与 SHAP prompt 分流返回合法建议桩,零真实网络
    stub = json.dumps([{"file_key": fk, "column": "cust_no", "role": "test_id", "basis": "压测桩"}
                       for fk in ("synth_X1", "synth_X2", "synth_Y")], ensure_ascii=False)

    def _llm_stub(messages, **kwargs):  # 兼容 run_id/category/node 归属 kwargs
        if "清洗前置分析助手" in messages[-1]["content"]:
            env = _read_env(run_id, "analysis_pre_join_clean")
            cv = env["results"]["clean_values"]
            return json.dumps({"text": "压测桩:清洗替换建议", "suggested_clean": [dict(r) for r in cv]},
                              ensure_ascii=False)
        if "初筛阈值分析助手" in messages[-1]["content"]:
            # 初筛建议桩:exclude 级阈值取敏感性候选中位,其余沿用 config,必过 validate_suggested_rules
            env = _read_env(run_id, "analysis_fst_var_select")
            cand = {s["stat"]: [c["threshold"] for c in s.get("candidates", [])]
                    for s in env["results"]["sensitivity"]}
            base = json.loads(Path(cfg_rel).read_text(encoding="utf-8"))["screen_rules"]
            suggested = [dict(r, value=cand[r["stat"]][len(cand[r["stat"]]) // 2])
                         if r["level"] == "exclude" and r["stat"] in cand else dict(r) for r in base]
            return json.dumps({"text": "压测桩:初筛阈值建议", "suggested_rules": suggested}, ensure_ascii=False)
        if "指标终筛分析助手" in messages[-1]["content"]:
            return json.dumps({"text": "压测桩:终筛删除建议", "suggested_drop": []}, ensure_ascii=False)
        if "SHAP 贡献漂移分析助手" in messages[-1]["content"]:
            return "压测桩:SHAP 漂移调整建议(纯文本,无结构化校验)"
        return stub

    llm_client.call_llm = _llm_stub

    from tools.mocks.gen_synth_data import generate
    t0 = time.perf_counter()
    paths = generate(n=args.rows, seed=args.seed)
    gen_sec = time.perf_counter() - t0

    cfg = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
    cfg["mock_mode"] = False
    cfg["tool_timeout_seconds"] = 1800
    cfg["search"]["n_trials"] = args.n_trials
    cfg["data"]["dict_file"] = paths["dict_file"]
    cfg["data"]["dict_name_col"] = "name"
    cfg["data"]["dict_desc_col"] = "desc"
    Path(cfg_rel).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    timings = []  # (步骤英文名, 秒, 峰值内存MB)

    # 数据窥探(data_peek):一次一文件,计时合并为一步
    agent = TOOL_REGISTRY["preprocess_agent"]()
    t0 = time.perf_counter()
    for path in paths["data_x"] + [paths["data_y"]]:
        st = json.loads(agent.call(json.dumps(
            {"step": "data_peek", "run_id": run_id, "config": cfg_rel, "input": path}, ensure_ascii=False)))
        assert st["status"] == "success", st
    timings.append(("data_peek", time.perf_counter() - t0, _peak_mb()))

    # 逐步驱动:locate_next 定位 → 直调 Agent 计时 → 决策步模拟确认
    while True:
        loc = locate_next(run_id)
        if loc["state"] == "done":
            break
        if loc["state"] == "paused":
            step = loc["step"]
            if loc.get("analysis_pending"):
                # 清洗/初筛/终筛前置分析异步辅助:先产分析信封(LLM 桩),下一轮再确认
                t0 = time.perf_counter()
                st = json.loads(TOOL_REGISTRY["analysis_agent"]().call(json.dumps(
                    {"step": step, "run_id": run_id, "config": cfg_rel}, ensure_ascii=False)))
                assert st["status"] == "success", st
                timings.append((f"analysis_{step}", time.perf_counter() - t0, _peak_mb()))
                continue
            if step == "column_role_infer":
                _confirm(run_id, step, phase="confirmed")
                # 重读磁盘 cfg:column_role_infer 已写回 data_x/data_y 文件登记,禁用旧内存副本覆盖
                cfg = json.loads(Path(cfg_rel).read_text(encoding="utf-8"))
                cfg["data"].update(
                    column_mapping={fk: {"cust_no": "test_id"} for fk in ("synth_X1", "synth_X2", "synth_Y")},
                    x_join_x_keys=["test_id"], y_join_x_keys=["test_id"], id_cols=["test_id"], ds_cols=[])
                Path(cfg_rel).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            elif step == "pre_join_clean":
                # 清洗决策门在执行前:确认写回前置分析信封,预填替换值登记为指标级清洗规则
                _confirm(run_id, "analysis_pre_join_clean")
                cfg = json.loads(Path(cfg_rel).read_text(encoding="utf-8"))
                cfg["data"]["clean_rules"] = _read_env(run_id, "analysis_pre_join_clean")["results"]["clean_values"]
                Path(cfg_rel).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            elif step in ("fst_var_select", "final_var_select"):
                # 初筛/终筛决策门在执行前:确认写回前置分析信封(口径同 tests/test_l2_real_workflow.py)
                _confirm(run_id, f"analysis_{step}")
            else:
                _confirm(run_id, step)
            continue
        step = loc["step"]
        params = {"step": step, "run_id": run_id, "config": cfg_rel}
        if step == "column_role_infer":
            params["data_y"] = "synth_Y"
        t0 = time.perf_counter()
        st = json.loads(TOOL_REGISTRY[loc["agent"]]().call(json.dumps(params, ensure_ascii=False)))
        sec = time.perf_counter() - t0
        if st["status"] != "success":
            print(json.dumps({"failed_step": step, "status": st, "workdir": workdir}, ensure_ascii=False))
            sys.exit(1)
        label = (f"analysis_{step}"
                 if loc["agent"] == "analysis_agent"
                 and step in ("pre_join_clean", "fst_var_select", "final_var_select") else step)
        timings.append((label, sec, _peak_mb()))

    # 验收断言:18 步骤信封 + 3 前置分析文件全 success、模型/报告产物存在
    files = sorted(Path("runs", run_id, "artifacts").glob(f"{run_id}_*.json"))
    assert len(files) == 21, f"artifact 数 {len(files)} != 21"
    assert {f.stem.removeprefix(f"{run_id}_") for f in files} == (
        {s["step"] for s in WORKFLOW} - {"fst_var_select"}
        | {"analysis_pre_join_clean", "analysis_fst_var_select", "analysis_final_var_select"})
    for f in files:
        assert json.loads(f.read_text(encoding="utf-8"))["status"] == "success"
    assert (Path("runs") / run_id / "runs" / run_id / "models" / f"{run_id}_model.txt").exists()
    assert (Path("runs") / run_id / "runs" / run_id / "reports" / f"{run_id}_final_report.xlsx").exists()
    assert not list(Path("runs").glob("*/errors/*.json"))

    total = sum(t[1] for t in timings)
    print(f"\n压测 run_id={run_id} rows={args.rows} seed={args.seed} n_trials={args.n_trials}")
    print(f"数据生成 {gen_sec:.2f}s;全链路合计 {total:.2f}s;峰值内存 {timings[-1][2]:.0f}MB\n")
    print("| 步骤英文名 | 耗时(s) | 峰值内存(MB,累计) |")
    print("|---|---|---|")
    for step, sec, mb in timings:
        print(f"| {step} | {sec:.2f} | {mb:.0f} |")

    os.chdir(ROOT)
    shutil.rmtree(workdir)


if __name__ == "__main__":
    main()