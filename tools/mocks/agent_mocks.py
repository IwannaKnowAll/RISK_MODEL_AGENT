# -*- coding: utf-8 -*-
# tools/mocks/agent_mocks.py — MOCK:Agent 级步骤 mock(column_role_infer/hyperparam_choose/final_report)
# 由对应 Agent stub 在 config mock_mode=true 时分派调用;信封协议与真实实现一致
# 决策步 mock 一律产 user_confirmed=false,确认写回由测试/用户模拟
import json
from pathlib import Path

from tools.common.artifact import BusinessError, read_latest, write_artifact

TOOL = "tools/mocks/agent_mocks.py"


def _line(out, status="success", summary=None, exit_code=0):
    """协议 4.5:function 直返单行 JSON,与工具状态行同构"""
    return json.dumps({"out": out, "status": status, "summary": summary or {}, "exit_code": exit_code},
                      ensure_ascii=False)


def _cfg_path(p):
    return p.get("config") or f"config/runs/{p['run_id']}.json"


def _upstream_error(p, step, e):
    """上游缺失/非 success → 失败信封落 errors/,先落库再返回"""
    out = write_artifact(p["run_id"], step, TOOL, params=p, status="error",
                         error={"code": e.code, "message": e.message, "hint": e.hint},
                         out_dir="errors")
    return _line(out, "error", exit_code=2)


def column_role_infer_mock(p):
    """MOCK 列角色推断:读 data_peek 信封,按列名语义产确定性角色表,phase=roles_pending 待确认。
    输入登记:首调必传 data_y(file_key),data_x 默认 peek 信封其余文件(除字典);按 peek 路径回写 run 级 config"""
    run_id = p["run_id"]
    try:
        peek = read_latest(run_id, "data_peek")["results"]
    except BusinessError as e:
        return _upstream_error(p, "column_role_infer", e)
    data_y = p.get("data_y")
    if not data_y:
        out = write_artifact(
            run_id, "column_role_infer", TOOL, params=p, status="error",
            error={"code": "missing_param",
                   "message": "column_role_infer 首调必传 data_y(标签文件 file_key)",
                   "hint": "请提供标签文件 file_key,已窥探:" + "、".join(peek)},
            out_dir="errors")
        return _line(out, "error", exit_code=2)
    cfg_path = _cfg_path(p)
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    dict_key = Path(cfg["data"].get("dict_file") or "").stem
    data_x = p.get("data_x") or [k for k in peek if k not in (data_y, dict_key)]
    cfg["data"]["data_x"] = [peek[k]["path"] for k in data_x]
    cfg["data"]["data_y"] = peek[data_y]["path"]
    Path(cfg_path).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    roles = []
    for fk in data_x + [data_y]:
        for col in peek[fk]["columns"]:
            if col == "cust_no":
                # 新列名锁定 {ROLE}_COL 大写;data_y 行禁 x_join_x(与真实实现同口径)
                role = "test_id"
                jk = "y_join_x" if fk == data_y else "x_join_x+y_join_x"
                new = "TEST_ID_COL"
                basis = "MOCK:列名语义 cust_no → 索引"
            elif fk == data_y and col == cfg["data"].get("target_col"):
                role, jk, new = "target", "not_key", "TARGET_COL"
                basis = "MOCK:命中 config target_col"
            elif fk == data_y and col == cfg["data"].get("month_col"):
                role, jk, new = "month", "not_key", "MONTH_COL"
                basis = "MOCK:命中 config month_col"
            elif fk in data_x:
                role, jk, new = "feature", "not_key", col
                basis = "MOCK:data_X 兜底 feature"
            else:
                role, jk, new = "target", "not_key", "TARGET_COL"
                basis = "MOCK:data_Y 兜底 target"
            roles.append({"file_key": fk, "column": col, "role": role, "join_key": jk,
                          "new_name": new, "suspect": False, "basis": basis, "source": "inferred"})
    # 文件×键可用性矩阵:与真实实现同口径,由角色表确定性派生(延迟导入避免模块级循环)
    from agents.preprocess_agent import CANONICAL_ID
    key_matrix = {fk: {k: any(r["file_key"] == fk and r["role"] == k for r in roles)
                       for k in CANONICAL_ID}
                  for fk in data_x + [data_y]}
    results = {"phase": "roles_pending", "column_roles": roles, "key_matrix": key_matrix,
               "user_confirmed": False}
    summary = {"files": len(data_x) + 1, "columns": len(roles),
               "features": sum(r["role"] == "feature" for r in roles)}
    out = write_artifact(run_id, "column_role_infer", TOOL, params=p, status="success",
                         results=results, summary=summary)
    return _line(out, "success", summary)


def hyperparam_choose_mock(p):
    """MOCK 超参挑选:读 bayes_search 信封 trials,取首位(目标值最优)为 chosen,待用户确认"""
    run_id = p["run_id"]
    try:
        env = read_latest(run_id, "bayes_search")
    except BusinessError as e:
        return _upstream_error(p, "hyperparam_choose", e)
    best = env["results"]["trials"][0]
    results = {"chosen_params": best["params"], "chosen_by": "user",
               "trial_id": best["trial_id"], "user_confirmed": False}
    summary = {"trial_id": best["trial_id"], "test_auc": best["metrics"]["test_auc"],
               "test_ks": best["metrics"]["test_ks"]}
    out = write_artifact(run_id, "hyperparam_choose", TOOL, params=p, status="success",
                         results=results, summary=summary)
    return _line(out, "success", summary)


def final_report_mock(p):
    """MOCK 最终报告:读 model_train_eval 信封,登记报告路径与 sheet 清单(不产 xlsx),schema 与真实实现对齐"""
    run_id = p["run_id"]
    try:
        read_latest(run_id, "model_train_eval")
    except BusinessError as e:
        return _upstream_error(p, "final_report", e)
    from tools.final_report import NOTE_SHEET, SHEETS  # sheet 清单单一事实源,避免与真实实现漂移
    xlsx_path = f"reports/{run_id}_final_report.xlsx"
    results = {"xlsx_path": xlsx_path, "sheets": [NOTE_SHEET] + SHEETS,
               "source_artifacts": [f"artifacts/{run_id}/{run_id}_model_train_eval.json"]}
    summary = {"sheets": len(SHEETS) + 1, "xlsx_path": xlsx_path}
    out = write_artifact(run_id, "final_report", TOOL, params=p, status="success",
                         results=results, summary=summary)
    return _line(out, "success", summary)