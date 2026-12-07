# -*- coding: utf-8 -*-
# server.py — Web 前端 server 层(FastAPI + uvicorn,浏览器原生 HTML,零 CDN)
# 用法:python server.py(固定 127.0.0.1:8000)
# 信封即状态唯一事实源:状态判定复用 agents/scheduler.locate_next,零新增状态存储
# T1 范围:只读端点(/api/runs、/api/runs/{id}/steps、/api/fs/tree、/api/fs/preview)+ 静态托管
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# scheduler 与 tools 均以项目根为相对路径基准,server 进程统一切到项目根
os.chdir(ROOT)
# 与 main.py 同口径:tools/ 入搜索路径,供 tools.common 内部绝对导入
sys.path.insert(0, str(ROOT / "tools"))

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from agents.scheduler import WORKFLOW, locate_next, _read_envelope, _step_done

#============== 步骤中文名映射(AGENTS.md 2.4 注册表镜像,同源改则同改) ===============

STEP_CN = {
    "data_peek": "数据窥探",
    "column_role_infer": "列角色推断",
    "pre_join_clean": "拼表前清洗",
    "data_join": "宽表连接",
    "missing_single_stats": "缺失单一值统计",
    "iv_decay_stats": "IV衰减率统计",
    "psi_stats": "PSI统计",
    "stat_wide_merge": "统计量宽表合并",
    "fst_var_select": "规则初筛",
    "correlation_cluster": "相关性聚簇",
    "pre_model_importance": "预模型重要度",
    "stat_wide_complete": "统计量宽表补齐",
    "final_var_select": "指标终筛",
    "bayes_search": "贝叶斯寻参",
    "shap_contrib_analysis": "SHAP贡献分析",
    "hyperparam_choose": "超参挑选",
    "model_train_eval": "正式建模评估",
    "model_save": "模型保存",
    "final_report": "最终报告",
    "analysis_fst_var_select": "初筛前置分析",  # 不入 WORKFLOW,初筛决策门控分析文件
}


def step_label(step):
    """步骤指代统一「中文名(英文名)」(AGENTS 2.2),禁止编号指代"""
    return f"{STEP_CN.get(step, step)}({step})"


#============== run 扫描与状态判定 ===============

RUN_ID_RE = re.compile(r"^(\d{8}_\d{6})_")  # run_id 格式 YYYYMMDD_HHMMSS(协议 5.4)


def _scan_run_ids():
    """扫描 artifacts/ 与 errors/ 信封文件名,按 run_id 归组,倒序返回"""
    ids = set()
    for d in ("artifacts", "errors"):
        p = ROOT / d
        if p.exists():
            for f in p.glob("*.json"):
                m = RUN_ID_RE.match(f.name)
                if m:
                    ids.add(m.group(1))
    return sorted(ids, reverse=True)


def _read_error_envelope(run_id, step):
    """读 errors/{run_id}_{step}.json 失败信封;缺失返回 None"""
    path = ROOT / "errors" / f"{run_id}_{step}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _run_status(run_id):
    """run 状态判定(与 locate_next 四态对齐,优先序:done→paused→失败→进行中)。
    失败判定:pending 且当前步骤失败信封存在;初筛前置分析路由时信封名用 analysis_fst_var_select"""
    loc = locate_next(run_id)
    state = loc["state"]
    if state == "done":
        return {"state": state, "status": "完成", "current_step": "final_report"}
    cur = loc["step"]
    err_step = "analysis_fst_var_select" if loc.get("agent") == "analysis_agent" else cur
    if state == "paused":
        status = "待确认"
    elif _read_error_envelope(run_id, err_step) is not None:
        status = "失败"
    else:
        status = "进行中"
    return {"state": state, "status": status, "current_step": cur}


#============== FastAPI 应用 ===============

app = FastAPI(title="风控建模 AGENT Web 前端")


@app.get("/")
def index():
    """静态托管:单 HTML 前端(webui/index.html)"""
    return FileResponse(ROOT / "webui" / "index.html", media_type="text/html")


@app.get("/api/runs")
def list_runs():
    """run 列表:run_id、当前步骤「中文名(英文名)」、状态(进行中/待确认/失败/完成)"""
    runs = []
    for run_id in _scan_run_ids():
        st = _run_status(run_id)
        runs.append({"run_id": run_id, **st, "current_step_label": step_label(st["current_step"])})
    return {"runs": runs}


@app.get("/api/runs/{run_id}/steps")
def run_steps(run_id: str):
    """单 run 步骤级信封浏览:注册表序 19 步,信封全字段透传;
    规则初筛(fst_var_select)特例:完成判定=stat_wide_merge 信封 results.waterfall,
    决策门=analysis_fst_var_select 信封 user_confirmed(与 locate_next 同口径)"""
    if not RUN_ID_RE.match(run_id + "_"):
        raise HTTPException(status_code=400, detail=f"非法 run_id:{run_id}(格式 YYYYMMDD_HHMMSS)")
    steps = []
    for s in WORKFLOW:
        step = s["step"]
        item = {
            "step": step,
            "label": step_label(step),
            "agent": s["agent"],
            "decision": s["decision"],
            "done": _step_done(run_id, step),
            "envelope": _read_envelope(run_id, step),
            "error_envelope": _read_error_envelope(run_id, step),
        }
        if step == "fst_var_select":
            # 无自身信封:waterfall 在统计量宽表合并(stat_wide_merge)信封,门控在分析信封
            aenv = _read_envelope(run_id, "analysis_fst_var_select")
            item["analysis_envelope"] = aenv
            item["error_envelope"] = _read_error_envelope(run_id, "analysis_fst_var_select")
            item["user_confirmed"] = bool(aenv and (aenv.get("results") or {}).get("user_confirmed", False))
        elif s["decision"]:
            env = item["envelope"]
            item["user_confirmed"] = bool(env and (env.get("results") or {}).get("user_confirmed", False))
        steps.append(item)
    return {"run_id": run_id, "locate": locate_next(run_id), "steps": steps}


#============== 资源管理器与文件预览 ===============

EXCLUDE_DIRS = {".git", "__pycache__", ".pytest_cache"}  # 目录树排除非内容目录


def _tree(p: Path):
    """递归目录树:目录在前、同类按名排序;path 为相对项目根路径"""
    children = []
    for c in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name)):
        rel = str(c.relative_to(ROOT))
        if c.is_dir():
            if c.name in EXCLUDE_DIRS:
                continue
            children.append({"name": c.name, "path": rel, "type": "dir", "children": _tree(c)})
        else:
            children.append({"name": c.name, "path": rel, "type": "file"})
    return children


@app.get("/api/fs/tree")
def fs_tree():
    """目录树:根=项目根,排除 .git/__pycache__/.pytest_cache"""
    return {"root": str(ROOT), "children": _tree(ROOT)}


def _safe_path(rel_path: str):
    """路径白名单:解析后必须位于项目根内且为存在的文件"""
    p = (ROOT / rel_path).resolve()
    if not p.is_relative_to(ROOT):
        raise HTTPException(status_code=403, detail="路径越界:仅允许项目根内文件")
    if not p.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在:{rel_path}")
    return p


@app.get("/api/fs/preview")
def fs_preview(path: str):
    """文件预览(后端截断):csv 前 5 行表格(utf-8/逗号,空单元格→null);
    json 信封整棵返回,前端树视图/表格切换;其余类型不支持预览"""
    p = _safe_path(path)
    suffix = p.suffix.lower()
    if suffix == ".csv":
        try:
            df = pd.read_csv(p, nrows=5, encoding="utf-8")
        except pd.errors.EmptyDataError:
            raise HTTPException(status_code=400, detail=f"CSV 文件为空(无表头):{path}")
        # to_json 统一处理 numpy 类型与 NaN→null,行数=min(5, 数据行数)
        rows = json.loads(df.to_json(orient="values", force_ascii=False))
        return {"kind": "table", "name": p.name, "columns": [str(c) for c in df.columns], "rows": rows}
    if suffix == ".json":
        return {"kind": "json", "name": p.name, "data": json.loads(p.read_text(encoding="utf-8"))}
    raise HTTPException(status_code=400, detail=f"不支持预览的文件类型:{suffix}(仅 csv/json)")


#============== 入口 ===============

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)