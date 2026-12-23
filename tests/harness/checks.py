# -*- coding: utf-8 -*-
# tests/harness/checks.py — HARNESS 评价检查器:终态/协议/轨迹 + 证据记录
# 口径对齐 HARNESS评估/评价方案.md:系统事实以信封为准,轨迹另核调用纪律;检查器只判定不推进
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from agents.scheduler import WORKFLOW
from conftest import ROOT

ENVELOPE_KEYS = {"run_id", "step", "tool", "timestamp", "params", "status", "results", "summary"}
ANALYSIS_STEPS = ("analysis_pre_join_clean", "analysis_fst_var_select", "analysis_final_var_select")
ERROR_CODES = {"missing_param", "invalid_param", "business_error", "invalid_data", "tool_missing", "unknown_error"}


def env_path(run_id, step):
    return Path("runs") / run_id / "artifacts" / f"{run_id}_{step}.json"


def read_env(run_id, step):
    return json.loads(env_path(run_id, step).read_text(encoding="utf-8"))


def expected_artifact_names():
    """命名注册表口径:19 步减规则初筛(无自身信封)+ 3 前置分析文件 = 21"""
    return {s["step"] for s in WORKFLOW} - {"fst_var_select"} | set(ANALYSIS_STEPS)


def check_final_state(run_id, expect_csv=False, expect_xlsx=False):
    """终态检查器:返回 {检查名: (ok, detail)},不抛异常,由调用方断言"""
    checks = {}
    files = sorted(Path("runs", run_id, "artifacts").glob(f"{run_id}_*.json"))
    names = {f.stem.removeprefix(f"{run_id}_") for f in files}
    checks["artifact_complete"] = (names == expected_artifact_names(), sorted(names))
    bad = []
    for f in files:
        env = json.loads(f.read_text(encoding="utf-8"))
        name = f.stem.removeprefix(f"{run_id}_")
        if not (ENVELOPE_KEYS <= set(env) and env["run_id"] == run_id and env["status"] == "success"
                and env["step"] == name.removeprefix("analysis_")):
            bad.append(name)
    checks["envelope_schema"] = (not bad, bad)
    # 决策门控:4 决策点 + 3 前置分析信封均须 user_confirmed=true
    gates = {}
    for s in ("column_role_infer", "hyperparam_choose") + ANALYSIS_STEPS:
        gates[s] = bool(read_env(run_id, s)["results"].get("user_confirmed"))
    checks["decision_gates"] = (all(gates.values()), gates)
    # 完成特判标记:初筛瀑布表写回 stat_wide_merge、data_join phase=joined
    wf = "waterfall" in read_env(run_id, "stat_wide_merge")["results"]
    joined = read_env(run_id, "data_join")["results"].get("phase") == "joined"
    checks["step_special_marks"] = (wf and joined, {"waterfall": wf, "phase_joined": joined})
    # 上下游特征数单调不增
    n_join = read_env(run_id, "data_join")["results"]["n_features"]
    n_screen = read_env(run_id, "stat_wide_merge")["results"]["waterfall"][-1]["remaining_count"]
    n_select = len(read_env(run_id, "final_var_select")["results"]["selected"])
    checks["feature_monotonic"] = (n_join >= n_screen >= n_select >= 1, [n_join, n_screen, n_select])
    # 产物文件(mock 通路不产 xlsx/csv,按场景开关)
    outs = {"model": Path("runs", run_id, "models", f"{run_id}_model.txt").exists()}
    if expect_xlsx:
        outs["xlsx"] = Path("runs", run_id, "reports", f"{run_id}_final_report.xlsx").exists()
    if expect_csv:
        outs["joined_csv"] = Path("runs", run_id, "data", f"{run_id}_joined.csv").exists()
        outs["stat_wide_csv"] = Path("runs", run_id, "data", f"{run_id}_stat_wide.csv").exists()
    checks["output_files"] = (all(outs.values()), outs)
    errs = list(Path("runs").glob("*/errors/*.json"))
    checks["no_error_envelope"] = (not errs, [str(p) for p in errs])
    return checks


def check_failure_envelope(run_id, step, code, hint_substr):
    """失败协议检查(协议 5.3/6):errors/ 信封完整、error 三要素、语义码枚举、hint 可执行、无成功信封"""
    checks = {}
    p = Path("runs") / run_id / "errors" / f"{run_id}_{step}.json"
    checks["failure_envelope_exists"] = (p.exists(), str(p))
    if p.exists():
        env = json.loads(p.read_text(encoding="utf-8"))
        err = env.get("error", {})
        checks["failure_schema"] = (ENVELOPE_KEYS <= set(env) and env["status"] != "success"
                                    and env["results"] == {}, env.get("status"))
        checks["error_triple"] = ({"code", "message", "hint"} <= set(err), sorted(err))
        checks["error_code_enum"] = (err.get("code") in ERROR_CODES and err.get("code") == code, err.get("code"))
        checks["error_hint"] = (hint_substr in err.get("hint", ""), err.get("hint"))
    checks["no_success_envelope"] = (not env_path(run_id, step).exists(), str(env_path(run_id, step)))
    return checks


class TrajectoryRecorder:
    """轨迹记录:wrap advance 注入 on_event 并记录每轮放行标记与执行步,供纪律断言"""

    def __init__(self):
        self.events = []
        self.calls = []

    def on_event(self, ev):
        self.events.append(ev)

    def wrap(self, advance_fn):
        def wrapped(*a, **kw):
            kw.setdefault("on_event", self.on_event)
            r = advance_fn(*a, **kw)
            self.calls.append({"dispatch_approved": kw.get("dispatch_approved", False),
                               "executed": [e["step"] for e in r.get("executed", [])],
                               "state": r.get("state")})
            return r
        return wrapped

    def check_discipline(self, exempt):
        """调度纪律:每步至多执行一次;未放行轮不得执行非豁免步;放行轮后非豁免步执行次数<=1"""
        checks = {}
        counts = Counter(e["step"] for e in self.events if e["event"] == "step_end")
        checks["no_rerun"] = (all(c <= 1 for c in counts.values()), dict(counts))
        viol = [c for c in self.calls
                if not c["dispatch_approved"] and any(s not in exempt for s in c["executed"])]
        checks["dispatch_gate"] = (not viol, viol)
        approvals = sum(1 for c in self.calls if c["dispatch_approved"])
        runs = Counter(s for c in self.calls for s in c["executed"])
        over = {s: n for s, n in runs.items() if s not in exempt and n > 1}
        checks["one_release_one_step"] = (not over, {"approvals": approvals, "over_run": over})
        return checks


def check_data_redline():
    """数据红线(AGENTS.md 8.2):测试沙箱内不得留真实业务数据痕迹,仅合成/脱敏数据可用"""
    leaks = [str(p) for p in Path("runs").glob("*/data/*") if p.name != ".gitignore"]
    leaks += [str(p) for p in Path("data").glob("*") if p.name != ".gitignore"] if Path("data").exists() else []
    return {"data_sandbox_clean": (not leaks, leaks)}


def read_token_usage(run_id):
    """成本账:聚合 runs/{run_id}/session/token_usage.json(真实 API 调用账本,llm_client 原子写);桩通路无账本返回零"""
    p = Path("runs") / run_id / "session" / "token_usage.json"
    if not p.exists():
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "by_category": {}}
    recs = json.loads(p.read_text(encoding="utf-8"))
    by = {}
    for r in recs:
        by[r["category"]] = by.get(r["category"], 0) + 1
    return {"calls": len(recs),
            "prompt_tokens": sum(r["prompt_tokens"] for r in recs),
            "completion_tokens": sum(r["completion_tokens"] for r in recs),
            "by_category": by}


def snapshot_envelopes(run_id):
    """信封时间戳快照:断点恢复场景断言上游未被重跑重写"""
    return {f.name: json.loads(f.read_text(encoding="utf-8"))["timestamp"]
            for f in Path("runs", run_id, "artifacts").glob("*.json")}


def _repo_version():
    """源 commit 短哈希:直读 .git/HEAD 与 ref 文件,不调 git 二进制(沙箱内 xcrun shim 不可用)"""
    head = (ROOT / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith("ref: "):
        return head[:7]
    ref = head[5:]
    p = ROOT / ".git" / ref
    if p.exists():
        return p.read_text(encoding="utf-8").strip()[:7]
    for line in (ROOT / ".git" / "packed-refs").read_text(encoding="utf-8").splitlines():
        if line.endswith(" " + ref):
            return line.split()[0][:7]
    return ""


def write_evidence(case_id, run_id, checks, extra=None):
    """证据 JSONL:每场景一条,落沙箱 harness_evidence/,基线跑后归档 HARNESS评估/证据/"""
    rec = {"case_id": case_id, "version": _repo_version(), "run_id": run_id,
           "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
           "checks": {k: {"pass": bool(ok), "detail": d} for k, (ok, d) in checks.items()},
           "verdict": "pass" if all(ok for ok, _ in checks.values()) else "fail"}
    if extra:
        rec.update(extra)
    d = Path("harness_evidence")
    d.mkdir(exist_ok=True)
    with (d / f"{case_id}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec
