# -*- coding: utf-8 -*-
# server.py — Web 前端 server 层(FastAPI + uvicorn,浏览器原生 HTML,零 CDN)
# 用法:python server.py(固定 127.0.0.1:8000)
# 信封即状态唯一事实源:状态判定复用 agents/scheduler.locate_next,零新增状态存储
# T1:只读端点+静态托管;T3:起 run + 流式对话(SSE)
import json
import os
import queue
import re
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# scheduler 与 tools 均以项目根为相对路径基准,server 进程统一切到项目根
os.chdir(ROOT)
# 与 main.py 同口径:tools/ 入搜索路径,供 tools.common 内部绝对导入
sys.path.insert(0, str(ROOT / "tools"))

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from agents.scheduler import WORKFLOW, advance, locate_next, _read_envelope, _step_done
from agents.llm_client import LLM_config
from agents.main_agent import build_main_agent
from tools.common.io_utils import new_run_id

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
    """扫描 run 级 config 与 artifacts/、errors/ 信封文件名,按 run_id 归组,倒序返回。
    config/runs 为 run 存在事实源(起 run 即复制):新 run 信封落库前即可见"""
    ids = set()
    for d, pat in (("config/runs", re.compile(r"^(\d{8}_\d{6})\.json$")),
                   ("artifacts", RUN_ID_RE), ("errors", RUN_ID_RE)):
        p = ROOT / d
        if p.exists():
            for f in p.glob("*.json"):
                m = pat.match(f.name)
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
    _check_run_id(run_id)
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


#============== 起 run 与流式对话(T3) ===============

def _check_run_id(run_id):
    """run_id 格式校验(协议 5.4:YYYYMMDD_HHMMSS)"""
    if not RUN_ID_RE.match(run_id + "_"):
        raise HTTPException(status_code=400, detail=f"非法 run_id:{run_id}(格式 YYYYMMDD_HHMMSS)")


class RunEvents:
    """run 生命周期事件队列:自增 id,内存保留(零新增磁盘状态存储);
    订阅者按 Last-Event-ID 断点补发,Condition 等待新事件"""

    def __init__(self):
        self.events = []
        self.cond = threading.Condition()

    def emit(self, evt):
        with self.cond:
            self.events.append({"id": len(self.events) + 1, **evt})
            self.cond.notify_all()

    def wait_from(self, last_id, timeout=15):
        """返回 id>last_id 的事件批;超时无新事件返回 None(订阅端发 keepalive)"""
        with self.cond:
            if len(self.events) <= last_id:
                if not self.cond.wait(timeout):
                    return None
            return list(self.events[last_id:])


class RunSession:
    """单 run 会话:主 Agent 实例+对话历史+入参登记;lock 保证同 run 串行推进"""

    def __init__(self):
        self.lock = threading.Lock()
        self.bot = None          # 懒装配(首次对话时)
        self.messages = []       # bot 对话历史(含状态机状态注记)
        self.display = []        # 前端展示历史(用户原始 query/助手全文)
        self.step_params = {}    # {步骤英文名: 额外入参},与 main.py 同口径
        self.events = RunEvents()  # 过程事件队列(/events SSE 事实源)


_sessions = {}
_sessions_lock = threading.Lock()


def _get_session(run_id):
    with _sessions_lock:
        if run_id not in _sessions:
            _sessions[run_id] = RunSession()
        return _sessions[run_id]


@app.post("/api/runs")
def create_run():
    """起新 run:生成 run_id,复制 default_config.json 为 run 级 config(与 main.py 同机制)"""
    run_id = new_run_id()
    run_cfg = ROOT / "config" / "runs" / f"{run_id}.json"
    run_cfg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "config" / "default_config.json", run_cfg)
    return {"run_id": run_id, "config": str(run_cfg.relative_to(ROOT))}


@app.get("/api/runs/{run_id}/chat")
def chat_history(run_id: str):
    """对话展示历史(run 切换/刷新恢复用);busy=本 run 是否正在推进"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    return {"run_id": run_id, "messages": sess.display, "busy": sess.lock.locked()}


def _msg_text(msg):
    """取消息文本:content 为 str 或多模态分片列表(与 llm_client.call_llm 同口径)"""
    content = msg.get("content", "")
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content


def _sse(evt):
    """SSE 帧:单行 JSON 载荷"""
    return "data: " + json.dumps(evt, ensure_ascii=False) + "\n\n"


def _chat_turn(sess, run_id, query, q):
    """对话轮工作线程:advance 确定性推进 → bot.run 流式生成 → 相邻 yield 差量入队。
    与 main.py chat 同口径:JSON 对象输入视为入参登记;状态机状态随用户消息附上"""
    try:
        try:
            p = json.loads(query)
        except json.JSONDecodeError:
            p = None
        if isinstance(p, dict):
            sess.step_params.update(p)
        sess.events.emit({"type": "state_read_start"})
        state = advance(run_id, step_params=sess.step_params,
                        on_event=lambda e: sess.events.emit({
                            "type": e["event"], "step": e["step"], "label": step_label(e["step"]),
                            **{k: v for k, v in e.items() if k not in ("event", "step")}}))
        sess.events.emit({"type": "state_read_end"})
        sess.events.emit({"type": "state", **state,
                          "label": step_label(state["step"]) if state.get("step") else None})
        q.put({"type": "state", "state": state})
        sess.messages.append({"role": "user",
                              "content": f"[run_id={run_id}] {query}\n[状态机状态]\n{json.dumps(state, ensure_ascii=False)}"})
        sess.display.append({"role": "user", "content": query})
        prev = ""
        response = []
        for response in sess.bot.run(sess.messages):
            cur = _msg_text(response[-1])
            delta = cur[len(prev):] if cur.startswith(prev) else cur
            prev = cur
            if delta:
                q.put({"type": "token", "delta": delta})
        sess.messages.extend(response)
        sess.display.append({"role": "assistant", "content": prev})
        q.put({"type": "done"})
    except Exception as e:
        q.put({"type": "error", "message": str(e)})
    finally:
        sess.lock.release()
        q.put(None)  # 结束哨兵


@app.post("/api/runs/{run_id}/chat")
def chat(run_id: str, query: str = Body(..., embed=True)):
    """流式对话(SSE):state→token*→done/error;同 run 串行,推进中返回 409"""
    _check_run_id(run_id)
    if not (ROOT / "config" / "runs" / f"{run_id}.json").exists():
        raise HTTPException(status_code=404, detail=f"run 级 config 不存在:config/runs/{run_id}.json,先起 run 或核对 run_id")
    if not LLM_config["api_key"]:
        raise HTTPException(status_code=400, detail="缺少环境变量 DEEPSEEK_API_KEY,设置后重启 server")
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    if sess.bot is None:
        sess.bot = build_main_agent(LLM_config)
    q = queue.Queue()
    threading.Thread(target=_chat_turn, args=(sess, run_id, query, q), daemon=True).start()

    def gen():
        while True:
            evt = q.get()
            if evt is None:
                break
            yield _sse(evt)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/runs/{run_id}/events")
def run_events(run_id: str, request: Request, last_id: int = 0):
    """过程事件 SSE:自增 id 断点补发(Last-Event-ID 头或 last_id 查询参,EventSource 自动重连语义)。
    事件源:scheduler.advance 回调(step_start/step_end)+ 对话轮状态检索/终态;run 生命周期内存保留"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    header = request.headers.get("last-event-id")
    start = int(header) if header else last_id

    def gen():
        last = start
        while True:
            batch = sess.events.wait_from(last)
            if batch is None:
                yield ": keepalive\n\n"
                continue
            for e in batch:
                yield f"id: {e['id']}\ndata: " + json.dumps(e, ensure_ascii=False) + "\n\n"
                last = e["id"]

    return StreamingResponse(gen(), media_type="text/event-stream")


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