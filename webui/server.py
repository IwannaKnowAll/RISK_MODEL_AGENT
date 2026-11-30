# -*- coding: utf-8 -*-
# webui/server.py — 前端交互窗口服务(FastAPI,本地 http://localhost:8001)
# 启动:python webui/server.py [--run-id YYYYMMDD_HHMMSS](项目根目录下运行;cwd 即数据根,artifacts/logs 落 cwd)
#       --run-id 指定已有 run 续跑(复用其 artifacts 与 config/runs/{run_id}.json);缺省新建 run
# 职责:对话驱动主 Agent(替代终端 input)、消息流 SSE 实时推送、trace 旁路落库、
#       产物清单/信封查看/数据预览(data_peek 信封 preview + joined parquet 前 5 行)
# 边界:单会话串行(一次一轮),只记录不计算;决策点确认走聊天回复
import asyncio
import json
import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # agents/main 从项目根导入;数据目录随 cwd(沙箱友好)
sys.path.insert(0, str(ROOT / "tools"))  # tools/common 内部用「from common.xxx」裸导入,与 CLI 直跑同口径

import pyarrow.parquet as pq
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from agents.main_agent import build_main_agent
from agents.preprocess_agent import PreprocessAgent, confirm_mapping, confirm_roles
from agents.tool_runner import ensure_run_config
from tools.common.artifact import BusinessError
from agents.trace import append_event, read_trace, trace_path
from main import LLM_config
from tools.common.io_utils import new_run_id

#============== 会话状态(单会话串行) ===============

STATE = {
    "run_id": new_run_id(),
    "messages": [],      # 对话历史,逐轮累积(与 main.py chat 同口径)
    "busy": False,       # 一轮进行中标志
    "bot": None,         # 主 Agent 实例,首轮惰性装配
}
LOCK = threading.Lock()


def set_run_id(run_id):
    """设定本会话 run_id 并确保 run 级 config 就绪;--run-id 指定时复用该 run 已有产物续跑"""
    STATE["run_id"] = run_id
    ensure_run_config(run_id)


SUBSCRIBERS = []         # SSE 订阅队列列表
LOOP = None              # 事件循环引用,工作线程经 call_soon_threadsafe 投递


def broadcast(event):
    """向全部 SSE 订阅者投递事件(线程安全)"""
    if LOOP is None:
        return
    for q in list(SUBSCRIBERS):
        LOOP.call_soon_threadsafe(q.put_nowait, event)


def _plain(m):
    """qwen-agent Message → 纯 dict:只留 role/name/content/function_call,content 列表取文本"""
    out = {}
    for k in ("role", "name", "function_call"):
        if m.get(k):
            out[k] = m[k]
    c = m.get("content", "")
    if isinstance(c, list):
        c = "".join(item.get("text", "") if isinstance(item, dict) else str(item) for item in c)
    out["content"] = c or ""
    return out


def _event_kind(m):
    """消息 → 调度事件类型:assistant 带 function_call=调度子 Agent;function/tool=工具结果;其余=发言"""
    if m.get("function_call"):
        return "function_call"
    if m.get("role") in ("function", "tool"):
        return "tool_result"
    return "assistant"


def _finalize(run_id, index, m):
    """定稿消息:落 trace + 推送 message 事件"""
    plain = _plain(m)
    append_event(run_id, {"kind": _event_kind(m), "index": index, "message": plain})
    broadcast({"kind": "message", "index": index, "message": plain})


def _run_turn(run_id, query):
    """工作线程:跑一轮 bot.run,增量消息定稿落库+推送,末条流式 partial"""
    resp = []
    finalized = 0      # 已定稿条数
    last_partial = None
    try:
        if STATE["bot"] is None:
            STATE["bot"] = build_main_agent(LLM_config)
        for resp in STATE["bot"].run(STATE["messages"]):
            # 除末条外全部定稿(末条仍在流式增长)
            while finalized < len(resp) - 1:
                _finalize(run_id, finalized, resp[finalized])
                finalized += 1
            if resp:
                cur = _plain(resp[-1])
                if cur != last_partial:
                    broadcast({"kind": "partial", "index": len(resp) - 1, "message": cur})
                    last_partial = cur
        while finalized < len(resp):
            _finalize(run_id, finalized, resp[finalized])
            finalized += 1
        STATE["messages"].extend(resp)
    except Exception as e:
        append_event(run_id, {"kind": "error", "message": str(e)})
        broadcast({"kind": "error", "message": str(e)})
    finally:
        with LOCK:
            STATE["busy"] = False
        broadcast({"kind": "done"})


#============== FastAPI 装配 ===============

@asynccontextmanager
async def lifespan(app):
    global LOOP
    LOOP = asyncio.get_running_loop()
    yield


app = FastAPI(lifespan=lifespan)
# 前端第三方库本地 vendor(marked/DOMPurify),离线可用
app.mount("/vendor", StaticFiles(directory=ROOT / "webui" / "static" / "vendor"), name="vendor")


class ChatBody(BaseModel):
    query: str


@app.get("/")
def index():
    # no-store:改码后刷新必得新 JS,杜绝旧标签页跑旧前端
    return FileResponse(ROOT / "webui" / "static" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/state")
def state():
    return {"run_id": STATE["run_id"], "busy": STATE["busy"],
            "api_key_present": bool(LLM_config.get("api_key"))}


def _continue_roles(run_id, mode):
    """阶段A 确认后固定续接:直接调预处理 Agent 产阶段B 推断表,不经主 Agent LLM"""
    try:
        line = PreprocessAgent().call({"step": "column_role_infer", "run_id": run_id,
                                       "phase": "roles", "mode": mode})
        m = {"role": "function", "name": "preprocess_agent", "content": line}
        append_event(run_id, {"kind": "tool_result", "message": m})
        broadcast({"kind": "message", "index": len(STATE["messages"]), "message": m})
    except Exception as e:
        append_event(run_id, {"kind": "error", "message": str(e)})
        broadcast({"kind": "error", "message": str(e)})
    finally:
        with LOCK:
            STATE["busy"] = False
        broadcast({"kind": "done"})


def _handle_confirm(run_id, query):
    """[CONFIRM] 结构化分流(契约见 AGENT/main_agent.md):同步校验+写 config+更新信封,
    原始回传只进 trace/广播不进对话历史;历史仅追加简短事实性注记"""
    try:
        payload = json.loads(query[len("[CONFIRM] "):])
        step, decisions = payload["step"], payload["decisions"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise HTTPException(400, "[CONFIRM] 回传须为 JSON:{step,decisions}")
    if step != "column_role_infer":
        raise HTTPException(400, f"server 结构化分流暂仅支持 column_role_infer,收到 {step}")
    with LOCK:
        if STATE["busy"]:
            raise HTTPException(409, "上一轮进行中,请等待完成")
        STATE["busy"] = True
    try:
        if "column_mapping" in decisions:
            env = confirm_mapping(run_id, decisions)  # 阶段A:校验失败抛错 → 400,前端按钮恢复
            mode = (env.get("params") or {}).get("mode", "infer")
            note = "[决策点已确认] column_role_infer 阶段A 列名映射已确认,config 已更新"
            worker = lambda: _continue_roles(run_id, mode)
        elif "column_roles" in decisions:
            if not LLM_config.get("api_key"):
                raise HTTPException(400, "缺少环境变量 DEEPSEEK_API_KEY,无法继续调度")
            confirm_roles(run_id, decisions)  # 阶段B
            note = ("[决策点已确认] column_role_infer 阶段B 列角色已确认,config 已更新,"
                    "请继续 WORKFLOW 下一步 pre_join_clean")
            worker = lambda: _run_turn(run_id, note)
        else:
            raise HTTPException(400, "decisions 须含 column_mapping(阶段A)或 column_roles(阶段B)")
    except (ValueError, BusinessError) as e:
        with LOCK:
            STATE["busy"] = False
        raise HTTPException(400, str(e))
    except HTTPException:
        with LOCK:
            STATE["busy"] = False
        raise
    append_event(run_id, {"kind": "user", "message": {"role": "user", "content": query}})
    broadcast({"kind": "user", "message": {"role": "user", "content": query}})
    STATE["messages"].append({"role": "user", "content": f"[run_id={run_id}] {note}"})
    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True, "run_id": run_id}


@app.post("/api/chat")
def chat(body: ChatBody):
    query = body.query.strip()
    if not query:
        raise HTTPException(400, "消息为空")
    if query.startswith("[CONFIRM] "):
        return _handle_confirm(STATE["run_id"], query)
    if not LLM_config.get("api_key"):
        raise HTTPException(400, "缺少环境变量 DEEPSEEK_API_KEY,无法调用 LLM")
    with LOCK:
        if STATE["busy"]:
            raise HTTPException(409, "上一轮进行中,请等待完成")
        STATE["busy"] = True
    run_id = STATE["run_id"]
    STATE["messages"].append({"role": "user", "content": f"[run_id={run_id}] {query}"})
    append_event(run_id, {"kind": "user", "message": {"role": "user", "content": query}})
    broadcast({"kind": "user", "message": {"role": "user", "content": query}})
    threading.Thread(target=_run_turn, args=(run_id, query), daemon=True).start()
    return {"ok": True, "run_id": run_id}


@app.get("/api/events")
async def events():
    q = asyncio.Queue()
    SUBSCRIBERS.append(q)

    async def gen():
        try:
            yield {"data": json.dumps({"kind": "hello", "run_id": STATE["run_id"]}, ensure_ascii=False)}
            while True:
                event = await q.get()
                yield {"data": json.dumps(event, ensure_ascii=False)}
        finally:
            SUBSCRIBERS.remove(q)

    return EventSourceResponse(gen())


@app.get("/api/history")
def history():
    """页面刷新恢复:对话历史 + 本 run 调度事件"""
    return {"run_id": STATE["run_id"],
            "messages": [_plain(m) for m in STATE["messages"]],
            "trace": read_trace(STATE["run_id"])}


class RollbackBody(BaseModel):
    turn: int


@app.post("/api/rollback")
def rollback(body: RollbackBody):
    """回退到第 turn 轮(0 起)用户对话发起前:截断对话历史与 trace,
    删除本 run 该轮起产生的 artifacts/errors 信封;不动 config/data/cache/models"""
    run_id = STATE["run_id"]
    with LOCK:
        if STATE["busy"]:
            raise HTTPException(409, "上一轮进行中,请等待完成")
        n = body.turn
        user_pos = [i for i, m in enumerate(STATE["messages"]) if m.get("role") == "user"]
        if n < 0 or n >= len(user_pos):
            raise HTTPException(400, f"turn 越界:当前共 {len(user_pos)} 轮用户对话")
        events = read_trace(run_id)
        user_ev = [i for i, e in enumerate(events) if e.get("kind") == "user"]
        if n >= len(user_ev):
            raise HTTPException(400, "调度日志与对话历史不一致,无法定位回退点")
        ts_cut = events[user_ev[n]]["timestamp"]
        idx = user_pos[n]
        # 信封 timestamp 与 trace 同为 ISO 秒级带时区格式,字符串比较即时间比较
        deleted = 0
        for d in ("artifacts", "errors"):
            for p in Path(d).glob(f"{run_id}_*.json"):
                try:
                    ts = json.loads(p.read_text(encoding="utf-8")).get("timestamp", "")
                except (json.JSONDecodeError, OSError):
                    continue  # 无时间戳可判定的信封不删
                if ts and ts >= ts_cut:
                    p.unlink()
                    deleted += 1
        keep = events[:user_ev[n]]
        trace_path(run_id).write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in keep), encoding="utf-8")
        removed = len(STATE["messages"]) - idx
        del STATE["messages"][idx:]
    return {"ok": True, "removed": removed, "remaining": idx, "deleted": deleted}


#============== 产物清单与信封 ===============

def _runs_scan():
    """扫 artifacts/ 与 errors/ 信封,按 run_id 归组(文件名 {run_id}_{step}.json)"""
    groups = {}
    for d in ("artifacts", "errors"):
        base = Path(d)
        if not base.exists():
            continue
        for p in sorted(base.glob("*.json")):
            run_id, step = p.name[:15], p.name[16:-5]
            try:
                env = json.loads(p.read_text(encoding="utf-8"))
                status, ts = env.get("status", "unknown"), env.get("timestamp", "")
            except (json.JSONDecodeError, OSError):
                status, ts = "unreadable", ""
            groups.setdefault(run_id, []).append(
                {"step": step, "status": status, "dir": d, "path": str(p), "timestamp": ts})
    return [{"run_id": rid, "items": items} for rid, items in sorted(groups.items(), reverse=True)]


@app.get("/api/runs")
def runs():
    return {"current": STATE["run_id"], "runs": _runs_scan()}


@app.get("/api/artifact")
def artifact(path: str):
    """信封原文;路径限定 artifacts/ 与 errors/ 下的 .json,防目录穿越"""
    p = Path(path).resolve()
    allowed = [Path(d).resolve() for d in ("artifacts", "errors")]
    if p.suffix != ".json" or not any(p.is_relative_to(a) for a in allowed):
        raise HTTPException(400, "路径须为 artifacts/ 或 errors/ 下的 JSON 信封")
    if not p.exists():
        raise HTTPException(404, f"信封不存在: {path}")
    return JSONResponse(json.loads(p.read_text(encoding="utf-8")))


@app.get("/api/trace")
def trace(run_id: str):
    return {"run_id": run_id, "events": read_trace(run_id)}


#============== 数据预览 ===============

@app.get("/api/preview")
def preview(run_id: str, source: str):
    """source=joined:pyarrow iter_batches 取宽表前 5 行,不全量加载;
    其余 source=任意 file_key(文件名去扩展名):读 data_peek 信封 results[source] 的 preview"""
    if source == "joined":
        p = Path("data") / f"{run_id}_joined.parquet"
        if not p.exists():
            raise HTTPException(404, f"宽表不存在: {p}")
        pf = pq.ParquetFile(p)
        batch = next(pf.iter_batches(batch_size=5), None)
        head = batch.to_pandas() if batch is not None else pf.schema_arrow.empty_table().to_pandas()
        rows = json.loads(head.to_json(orient="records", date_format="iso"))
        return {"source": source, "columns": head.columns.tolist(), "rows": rows,
                "meta": {"n_rows": pf.metadata.num_rows, "path": str(p)}}
    p = Path("artifacts") / f"{run_id}_data_peek.json"
    if not p.exists():
        raise HTTPException(404, f"数据窥探信封不存在: {p}")
    env = json.loads(p.read_text(encoding="utf-8"))
    r = env.get("results", {}).get(source)
    if r is None:
        raise HTTPException(404, f"信封中无 {source} 的窥探结果,先对该文件执行数据窥探(data_peek)")
    return {"source": source, "columns": [c["name"] for c in r["columns"]], "rows": r["preview"],
            "meta": {k: r[k] for k in ("file_name", "n_rows", "n_columns",
                                       "file_size_human", "est_full_memory_human")}}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default=None,
                    help="复用既有 run_id 续跑(读该 run 的 artifacts 与 config/runs/{run_id}.json);缺省新建 run")
    set_run_id(ap.parse_args().run_id or new_run_id())  # 并确保 run 级 config 就绪
    print(f"交互窗口:http://localhost:8001  run_id:{STATE['run_id']}")
    uvicorn.run(app, host="127.0.0.1", port=8001)