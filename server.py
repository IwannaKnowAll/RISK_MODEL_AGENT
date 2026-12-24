# -*- coding: utf-8 -*-
# server.py — Web 前端 server 层(FastAPI + uvicorn,浏览器原生 HTML,零 CDN)
# 用法:python server.py(固定 127.0.0.1:8003)
# 信封即状态唯一事实源:状态判定复用 agents/scheduler.locate_next;会话记忆落 runs/{run_id}/session/session.json
# T1:只读端点+静态托管;T3:起 run + 流式对话(SSE)
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# scheduler 与 tools 均以项目根为相对路径基准,server 进程统一切到项目根
os.chdir(ROOT)
# 与 main.py 同口径:tools/ 入搜索路径,供 tools.common 内部绝对导入
sys.path.insert(0, str(ROOT / "tools"))

import pandas as pd
from openpyxl import load_workbook
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from qwen_agent.tools.base import TOOL_REGISTRY

from agents.scheduler import (WORKFLOW, advance, locate_next, is_dispatch_release, bad_param_value,
                              bad_param_type, _read_envelope, _step_done, step_label,
                              PARAM_TEMPLATES, REQUIRED_PARAMS, opening_text)
from agents.tool_runner import run_tool
from agents.llm_client import LLM_config, LLM_UNITS, write_model_overrides, resolve_model
from agents.main_agent import build_main_agent
from agents.param_parser import parse_query
from tools.common import paths
from tools.common.io_utils import new_run_id
from tools.common.artifact import analysis_lock, write_artifact
from tools.role_precheck import derive_column_mapping, derive_join_keys, precheck as role_precheck_calc

# 步骤命名/入参模板/必填键表/开场引导单源已下沉 agents/scheduler.py(经顶部 import 引入)

_STEP_ORDER = [s["step"] for s in WORKFLOW]  # 注册表序(回退锚/作废范围推导用)


def _turn_anchor(state):
    """对话轮步骤锚:该轮 executed 与 locate 步的最大注册表序;done=末步;无步可锚 None"""
    if state.get("state") == "done":
        return len(_STEP_ORDER) - 1
    idxs = [_STEP_ORDER.index(e["step"]) for e in state.get("executed", [])
            if e.get("step") in _STEP_ORDER]
    if state.get("step") in _STEP_ORDER:
        idxs.append(_STEP_ORDER.index(state["step"]))
    return max(idxs) if idxs else None


#============== run 扫描与状态判定 ===============

RUN_ID_RE = re.compile(r"^(\d{8}_\d{6})_")  # run_id 格式 YYYYMMDD_HHMMSS(协议 5.4)
RUN_DIR_RE = re.compile(r"^\d{8}_\d{6}$")  # runs/ 一级子目录名全匹配 run_id


def _scan_run_ids():
    """扫描 runs/ 一级 run 子目录名,倒序返回(run 级聚合:config/信封/数据/会话均在 run 目录内)。
    起 run 即建 run 目录复制 config:新 run 信封落库前即可见"""
    p = ROOT / paths.RUNS_DIR
    if not p.exists():
        return []
    return sorted((sub.name for sub in p.iterdir()
                   if sub.is_dir() and RUN_DIR_RE.match(sub.name)), reverse=True)


def _read_error_envelope(run_id, step):
    """读 runs/{run_id}/errors/{run_id}_{step}.json 失败信封;缺失返回 None"""
    path = ROOT / paths.error_path(run_id, f"{run_id}_{step}.json")
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _err_step(loc):
    """失败信封步名单源:清洗/初筛/终筛前置分析(analysis_pending 且步为三门控步)
    用 analysis_{step},其余用步骤本名(final_report 虽属分析 Agent 仍用本名)"""
    cur = loc.get("step")
    if loc.get("analysis_pending") and cur in ("pre_join_clean", "fst_var_select", "final_var_select"):
        return f"analysis_{cur}"
    return cur


def _run_status(run_id):
    """run 状态判定(与 locate_next 四态对齐,优先序:done→paused→失败→进行中)。
    失败判定:pending 且当前步骤失败信封存在;前置分析路由时信封名用 analysis_{step}(_err_step)"""
    loc = locate_next(run_id)
    state = loc["state"]
    if state == "done":
        return {"state": state, "status": "完成", "current_step": "final_report"}
    cur = loc["step"]
    err_step = _err_step(loc)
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


# 数据窥探(data_peek)合法文件后缀:与 tools/csv_peek.py 仅支持 CSV 同源,改则同改
_PEEK_LEGAL_EXTS = {".csv"}


@app.get("/api/files")
def list_dir(dir: str | None = None):
    """文件勾选卡目录浏览(只读,不落库):单层列出目录下文件夹与文件,默认项目根目录;
    排序:合法后缀文件 → 文件夹 → 其他文件,组内按名;legal=可勾选(数据窥探仅支持 csv)"""
    root = Path(dir).resolve() if dir else ROOT
    if not root.is_dir():
        raise HTTPException(400, detail=f"路径不存在或非目录:{root}")
    try:
        entries = [{"name": p.name, "is_dir": p.is_dir(), "abs": str(p),
                    "legal": not p.is_dir() and p.suffix.lower() in _PEEK_LEGAL_EXTS}
                   for p in root.iterdir()]
    except OSError as e:
        raise HTTPException(400, detail=f"目录不可读:{root}({e})")
    entries.sort(key=lambda x: (0 if x["legal"] else 1 if x["is_dir"] else 2, x["name"]))
    parent = str(root.parent) if root.parent != root else None
    return {"dir": str(root), "parent": parent, "entries": entries}


def _run_alias(run_id):
    """显示别名(UI 元数据,事实源 runs/{run_id}/session/run_meta.json);缺失返回空串"""
    path = ROOT / paths.run_meta_path(run_id)
    if not path.exists():
        return ""
    return json.loads(path.read_text(encoding="utf-8")).get("alias", "")


@app.get("/api/runs")
def list_runs():
    """run 列表:run_id、显示别名 alias、当前步骤「中文名(英文名)」、状态(进行中/待确认/失败/完成)"""
    runs = []
    for run_id in _scan_run_ids():
        st = _run_status(run_id)
        runs.append({"run_id": run_id, "alias": _run_alias(run_id), **st,
                     "current_step_label": step_label(st["current_step"])})
    return {"runs": runs}


@app.get("/api/runs/{run_id}/steps")
def run_steps(run_id: str):
    """单 run 步骤级信封浏览:注册表序 19 步,信封全字段透传;
    规则初筛(fst_var_select)特例:完成判定=stat_wide_merge 信封 results.waterfall;
    清洗/初筛/终筛决策门=analysis_{step} 信封 user_confirmed(与 locate_next 同口径),
    清洗/终筛自身信封保留透传"""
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
            "param_template": PARAM_TEMPLATES.get(step),
        }
        if step in ("pre_join_clean", "fst_var_select", "final_var_select"):
            # 门控在分析信封(初筛无自身信封,waterfall 在 stat_wide_merge;清洗/终筛自身信封保留)
            aenv = _read_envelope(run_id, f"analysis_{step}")
            item["analysis_envelope"] = aenv
            item["error_envelope"] = _read_error_envelope(run_id, f"analysis_{step}")
            item["analysis_error_envelope"] = _read_error_envelope(run_id, f"analysis_{step}")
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


def _session_path(run_id):
    """run 级会话记忆落盘路径(runs/ 已 gitignore)"""
    return ROOT / paths.session_dir(run_id) / "session.json"


def _save_session(sess):
    """会话记忆落盘:原子写(tmp+os.replace);events 含 id,恢复后自增 id 天然续接"""
    payload = {
        "messages": sess.messages, "display": sess.display, "msg_marks": sess.msg_marks,
        "notes": sess.notes, "step_params": sess.step_params,
        "rerun_peek": sess.rerun_peek, "peek_queue": sess.peek_queue,
        "pending_list_files": sess.pending_list_files,
        "events": sess.events.events,
    }
    path = _session_path(sess.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class RunEvents:
    """run 生命周期事件队列:自增 id;订阅者按 Last-Event-ID 断点补发,Condition 等待新事件;
    on_emit 回调:每次 emit 后触发会话记忆落盘"""

    def __init__(self, on_emit=None):
        self.events = []
        self.cond = threading.Condition()
        self.on_emit = on_emit

    def emit(self, evt):
        with self.cond:
            self.events.append({"id": len(self.events) + 1, **evt})
            self.cond.notify_all()
            if self.on_emit:
                self.on_emit()

    def wait_from(self, last_id, timeout=15):
        """返回 id>last_id 的事件批;超时无新事件返回 None(订阅端发 keepalive)"""
        with self.cond:
            if len(self.events) <= last_id:
                if not self.cond.wait(timeout):
                    return None
            return list(self.events[last_id:])


class RunSession:
    """单 run 会话:主 Agent 实例+对话历史+入参登记;lock 保证同 run 串行推进;
    会话记忆持久化 runs/{run_id}/session/session.json,服务重启后懒恢复(bot/lock 不持久化)"""

    def __init__(self, run_id):
        self.run_id = run_id
        self.lock = threading.Lock()
        self.bot = None          # 懒装配(首次对话时)
        self.messages = []       # bot 对话历史(含状态机状态注记)
        self.display = []        # 前端展示历史(用户原始 query/助手全文)
        self.step_params = {}    # {步骤英文名: 额外入参},与 main.py 同口径
        self.events = RunEvents(on_emit=lambda: _save_session(self))  # 过程事件队列(/events SSE 事实源)
        self.msg_marks = []      # 与 display 1:1 对齐:该展示条目录入时 messages 长度(回退截断锚)
        self.notes = []          # [(messages 下标, 步骤注册表序)] confirm 系统注记登记(回退联删)
        self.rerun_peek = False  # data_peek 重入标记:信封已存在又新登记该步入参,放行轮强制重执行数据窥探(data_peek)
        self.peek_queue = []     # peek 拆分队列:input 为路径 list 时的余值,每轮窥探成功后自动登记下一个
        self.pending_list_files = None  # 自然语言文件清单待执行动作:回显后等「继续」才直调(与 JSON 登记同纪律)
        self.analysis_inflight = set()  # 异步前置分析进行中的筛选步集合(不持久化)
        self.analysis_inflight_lock = threading.Lock()
        self._restore()

    def _restore(self):
        """磁盘恢复会话记忆;文件缺失保持空会话;notes JSON 列表解包用法与元组兼容"""
        path = _session_path(self.run_id)
        if not path.exists():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        self.messages = data["messages"]
        self.display = data["display"]
        self.msg_marks = data["msg_marks"]
        self.notes = data["notes"]
        self.step_params = data["step_params"]
        self.rerun_peek = data["rerun_peek"]
        self.peek_queue = data.get("peek_queue", [])  # 新增字段,存量会话文件无此键
        self.pending_list_files = data["pending_list_files"]
        self.events.events = data["events"]


_sessions = {}
_sessions_lock = threading.Lock()


def _get_session(run_id):
    with _sessions_lock:
        if run_id not in _sessions:
            _sessions[run_id] = RunSession(run_id)
        return _sessions[run_id]


@app.post("/api/runs")
def create_run():
    """起新 run:生成 run_id,复制 default_config.json 为 run 级 config(与 main.py 同机制);
    开场引导(scheduler.opening_text 单源)注入会话历史:确定性直回不经 LLM、不推进流程、零信封,
    注入纪律与 _echo_turn 对齐(msg_marks 先记锚再入 messages);step_idx=None 不锚步骤,回退不截开场白"""
    run_id = new_run_id()
    run_cfg = ROOT / paths.run_config_path(run_id)
    run_cfg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "config" / "default_config.json", run_cfg)
    sess = _get_session(run_id)
    text = opening_text(run_id)
    sess.msg_marks.append(len(sess.messages))
    sess.messages.append({"role": "user",
                          "content": f"[系统注记] 新 run 已启动,开场引导已呈现给用户:\n{text}"})
    sess.display.append({"role": "assistant", "content": text, "step_idx": None})
    # 起 run 即推文件勾选卡事件(仅 Web 渲染,CLI 无此通路);回放同机制重建
    sess.events.emit({"type": "peek_select", "step": "data_peek",
                      "label": step_label("data_peek"), "dir": str(ROOT)})
    _save_session(sess)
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


def _emit_step_event(sess, e):
    """scheduler 回调事件 → run 事件队列(补步骤中文名标签)"""
    sess.events.emit({"type": e["event"], "step": e["step"], "label": step_label(e["step"]),
                      **{k: v for k, v in e.items() if k not in ("event", "step")}})


def _emit_state(sess, state):
    """终态 state 事件;清洗/初筛/终筛 analysis_pending 时附分析失败信封并自动触发异步前置分析"""
    step = state.get("step")
    evt = {"type": "state", **state, "label": step_label(step) if step else None}
    pending = state.get("analysis_pending") and step in ("pre_join_clean", "fst_var_select", "final_var_select")
    if pending:
        evt["analysis_error"] = _read_error_envelope(sess.run_id, f"analysis_{step}")
    sess.events.emit(evt)
    if pending:
        _start_analysis(sess, sess.run_id, step)  # 返回值忽略;只拿 inflight 锁,无死锁


def _emit_analysis(sess, evt):
    """异步分析过程事件:短暂持 sess.lock 保护会话持久化(_save_session)"""
    with sess.lock:
        sess.events.emit(evt)


def _start_analysis(sess, run_id, step):
    """启动异步前置分析后台线程;同步已在进行返 False(只拿 inflight 锁,不占 sess.lock)"""
    with sess.analysis_inflight_lock:
        if step in sess.analysis_inflight:
            return False
        sess.analysis_inflight.add(step)
    threading.Thread(target=_analysis_bg, args=(sess, run_id, step), daemon=True).start()
    return True


def _analysis_bg(sess, run_id, step):
    """异步前置分析后台:直调分析 Agent 产分析信封;失败不阻塞确认,只发事件+落失败信封"""
    label = step_label("analysis_" + step)
    try:
        _emit_analysis(sess, {"type": "analysis_start", "step": step, "label": label})
        line = TOOL_REGISTRY["analysis_agent"]().call(
            json.dumps({"step": step, "run_id": run_id}, ensure_ascii=False))
        r = json.loads(line)
        if r.get("status") == "success":
            env = _read_envelope(run_id, f"analysis_{step}") or {}
            _emit_analysis(sess, {"type": "analysis_done", "step": step, "label": label,
                                  "results": env.get("results") or {},
                                  "summary": env.get("summary") or {}})
        else:
            # 失败详情在 out 路径信封(协议 5.3),读信封取 error
            error = {}
            out = r.get("out")
            if out and Path(out).exists():
                error = json.loads(Path(out).read_text(encoding="utf-8")).get("error") or {}
            _emit_analysis(sess, {"type": "analysis_failed", "step": step, "label": label,
                                  "error": error})
    except Exception as e:  # noqa: BLE001
        error = {"code": "unknown_error", "message": str(e),
                 "hint": "在确认卡点「重新分析」重试"}
        write_artifact(run_id, step, "server.py", params={"step": step}, status="error",
                       error=error, name=f"{run_id}_analysis_{step}.json")
        _emit_analysis(sess, {"type": "analysis_failed", "step": step, "label": label,
                              "error": {"code": "unknown_error", "message": str(e)}})
    finally:
        with sess.analysis_inflight_lock:
            sess.analysis_inflight.discard(step)


def _now_ts():
    """服务端录入时间(东八区,ISO 秒级):用户消息气泡悬停时间显示用"""
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _echo_turn(sess, run_id, query, text, q, note=None):
    """确定性早退分支单入口:用户原话先入 messages(下轮 LLM 可见,防失忆让用户重发),
    再入系统注记;display 双条、msg_marks 两次,与主路径 _chat_turn 对齐。
    note:注记文本,缺省与展示文本相同"""
    anchor = _turn_anchor(locate_next(run_id))
    sess.msg_marks.append(len(sess.messages))
    sess.messages.append({"role": "user", "content": f"[run_id={run_id}] {query}"})
    sess.display.append({"role": "user", "content": query, "step_idx": anchor,
                         "ts": _now_ts(), "executed": []})  # 早退分支不执行 WORKFLOW 步
    sess.msg_marks.append(len(sess.messages))
    sess.messages.append({"role": "user",
                          "content": f"[系统注记] {note if note is not None else text}"})
    sess.display.append({"role": "assistant", "content": text, "step_idx": anchor})
    q.put({"type": "token", "delta": text})
    q.put({"type": "done"})


def _generic_list_files(sess, run_id, query, params, q):
    """通用工具 文件清单(list_files)分支:run_tool 直调脚本,清单 Markdown 原文直回 CHAT;
    不走 advance/LLM,流程状态不变;成功失败均不落库(AGENTS 2.5);结果注记入对话历史供下轮 LLM 可见"""
    if not isinstance(params, dict) or not isinstance(params.get("input"), str) or not params["input"]:
        text = '文件清单(list_files)缺参:请发送 {"list_files": {"input": "<目录路径>"}}'
    else:
        line = run_tool("tools/common/list_files.py", run_id, "list_files",
                        extra_args=["--input", params["input"]])
        st = json.loads(line)
        if st["status"] == "success":
            text = st["results"]["markdown"]
        else:
            err = st.get("error") or {}
            text = f"文件清单(list_files)失败:{err.get('message')}(提示:{err.get('hint')})"
    _echo_turn(sess, run_id, query, text, q,
               note=f"通用工具 文件清单(list_files)已执行,结果:\n{text}")


def _pending_list_files_echo(sess, run_id, query, params, q):
    """自然语言文件清单(list_files)请求:登记待执行动作并回显,用户回复「继续」才直调;
    缺目录路径不登记 pending,引导补参;不推进流程、不走 LLM"""
    inp = params.get("input")
    if isinstance(inp, str) and inp:
        sess.pending_list_files = params
        text = f"已理解为文件清单(list_files)请求,目录:`{inp}`。回复「继续」执行。"
    else:
        text = ("文件清单(list_files)缺少入参:请说明目录路径,"
                '或发送 {"list_files": {"input": "<目录路径>"}}')
    _echo_turn(sess, run_id, query, text, q)


def _vet_params(p):
    """入参登记复核(JSON 与自然语言两路共用):占位/空串值视同缺键不登记;
    data_peek input 为文件路径 list → 拆分:首文件可登记,余值入 peek 队列(逐轮一文件);
    list 元素含占位/非字符串/存在目录 → 整组拒绝带原值;
    其余类型非法(scheduler.bad_param_type 单源)直接拒绝,交调用方回引导;
    data_peek input 为存在目录 → 返回该目录交调用方转文件清单引导(目录≠文件,先列清单再选文件)。
    返回 (可登记 params, 转路由目录 or None, 非法键列表 [(step, k, v)], peek 队列余值 list)"""
    clean, reroute, rejects, queue = {}, None, [], []
    for step, kv in p.items():
        if not isinstance(kv, dict):
            clean[step] = kv
            continue
        kept = {}
        for k, v in kv.items():
            if bad_param_value(v):
                continue
            if step == "data_peek" and k == "input" and isinstance(v, list):
                if v and all(isinstance(x, str) and not bad_param_value(x) and not Path(x).is_dir()
                             for x in v):
                    kept[k] = v[0]
                    queue = v[1:]
                else:
                    rejects.append((step, k, v))
                continue
            if bad_param_type(step, k, v):
                rejects.append((step, k, v))
                continue
            if step == "data_peek" and k == "input" and Path(v).is_dir():
                reroute = v
                continue
            kept[k] = v
        if kept:
            clean[step] = kept
    return clean, reroute, rejects, queue


def _type_reject_echo(sess, run_id, query, rejects, q):
    """入参类型非法登记拒绝引导:确定性文字直回(与占位不登记同纪律),
    零信封、不走 LLM、不推进流程;注记带原值入对话历史,
    防 LLM 下轮误宣称 list 可用或丢失用户给过的值让用户重发"""
    lines = ["入参非法,未登记:"]
    for step, k, v in rejects:
        lines.append(f"- {step_label(step)} {k}:实际 {type(v).__name__}:{json.dumps(v, ensure_ascii=False)}")
    lines.append("数据窥探(data_peek) input 接受单个文件路径或文件路径列表(自动拆分,逐轮一文件);"
                 "列表元素须全为非占位文件路径字符串且非目录。登记后回复「继续」执行。")
    _echo_turn(sess, run_id, query, "\n".join(lines), q)


def _consume_peek_queue(sess, run_id, state):
    """peek 拆分队列消费:本轮数据窥探(data_peek)成功且队列非空 → 登记下一个文件并置重入标记,
    状态覆写为数据窥探(data_peek)待放行(executed 保留本轮执行行);返回 (新状态, 队列注记 or 空串)"""
    if not sess.peek_queue or not any(e["step"] == "data_peek" and e.get("status") == "success"
                                      for e in state.get("executed", [])):
        return state, ""
    nxt = sess.peek_queue.pop(0)
    sess.step_params["data_peek"] = {"input": nxt}
    sess.rerun_peek = True
    agent = next(s["agent"] for s in WORKFLOW if s["step"] == "data_peek")
    state = {"state": "await_dispatch", "step": "data_peek", "agent": agent,
             "summary": state.get("summary", {}), "executed": state.get("executed", [])}
    note = f"[peek拆分队列] 已登记下一个文件:{nxt},队列剩余 {len(sess.peek_queue)} 个,回复「继续」执行"
    return state, note


def _chat_turn(sess, run_id, query, q):
    """对话轮工作线程:缺参前置门 → advance 单步推进 → bot.run 流式生成 → 相邻 yield 差量入队。
    与 main.py chat 同口径:JSON 对象输入视为入参登记(只登记不执行,调度门等「继续/执行/开始」放行);
    非 JSON 自然语言先过 param_parser:params→登记+回显、list_files→pending 等放行、release→放行、chat→对话;
    放行轮至多执行一步即停;状态机状态随用户消息附上。
    例外:JSON 含 list_files 键 → 通用工具分支立即直调,不推进流程"""
    try:
        try:
            p = json.loads(query)
        except json.JSONDecodeError:
            p = None
        release = is_dispatch_release(query)  # 短指令全匹配放行单源,命中则免解析器 LLM 调用
        parsed_note = ""  # 自然语言解析入参注记:随用户消息附上,供 LLM 回显
        if isinstance(p, dict):
            if "list_files" in p:
                _generic_list_files(sess, run_id, query, p["list_files"], q)
                return
            p, reroute_dir, rejects, peek_queue = _vet_params(p)
            if rejects:
                _type_reject_echo(sess, run_id, query, rejects, q)
                return
            if reroute_dir:
                _pending_list_files_echo(sess, run_id, query, {"input": reroute_dir}, q)
                return
            sess.step_params.update(p)
            if "data_peek" in p:
                sess.peek_queue = peek_queue  # 新登记替换旧队列;单文件登记(queue=[])清空队列
                if _read_envelope(run_id, "data_peek") is not None:
                    sess.rerun_peek = True  # 信封已存在又新登记窥探文件:放行轮强制重执行数据窥探(data_peek)
        elif not release:
            parsed = parse_query(query, locate_next(run_id), PARAM_TEMPLATES, REQUIRED_PARAMS,
                                 [d["content"] for d in sess.display[-6:]], run_id=run_id)
            if parsed["intent"] == "params":
                p, reroute_dir, rejects, peek_queue = _vet_params(parsed["params"])
                if rejects:
                    _type_reject_echo(sess, run_id, query, rejects, q)
                    return
                if reroute_dir:
                    _pending_list_files_echo(sess, run_id, query, {"input": reroute_dir}, q)
                    return
                sess.step_params.update(p)
                if "data_peek" in p:
                    sess.peek_queue = peek_queue  # 新登记替换旧队列;单文件登记清空队列
                    if _read_envelope(run_id, "data_peek") is not None:
                        sess.rerun_peek = True
                parsed_note = f"\n[自然语言解析入参] {json.dumps(p, ensure_ascii=False)}"
            elif parsed["intent"] == "list_files":
                _pending_list_files_echo(sess, run_id, query, parsed["params"], q)
                return
            elif parsed["intent"] == "release":
                release = True
            # intent=chat:原对话轮,不放行
        if release and sess.pending_list_files is not None:
            params = sess.pending_list_files  # 放行先消耗待执行文件清单动作,不推进 WORKFLOW
            sess.pending_list_files = None
            _generic_list_files(sess, run_id, query, params, q)
            return
        sess.events.emit({"type": "state_read_start"})
        # 缺参前置门在 advance 内逐执行步校验(required_params),缺参返回 need_params 不落失败信封
        rerun = "data_peek" if release and sess.rerun_peek else None
        if release:
            sess.rerun_peek = False  # 放行已消耗,重入标记清除
        state = advance(run_id, step_params=sess.step_params,
                        on_event=lambda e: _emit_step_event(sess, e),
                        required_params=REQUIRED_PARAMS,
                        dispatch_approved=release, rerun_step=rerun)
        state, queue_note = _consume_peek_queue(sess, run_id, state)
        if state["state"] == "need_params":
            state["param_template"] = PARAM_TEMPLATES.get(state["step"])
        sess.events.emit({"type": "state_read_end"})
        _emit_state(sess, state)
        q.put({"type": "state", "state": state})
        anchor = _turn_anchor(state)
        queue_suffix = f"\n{queue_note}" if queue_note else ""
        sess.msg_marks.append(len(sess.messages))
        sess.messages.append({"role": "user",
                              "content": f"[run_id={run_id}] {query}{parsed_note}{queue_suffix}\n[状态机状态]\n{json.dumps(state, ensure_ascii=False)}"})
        sess.display.append({"role": "user", "content": query, "step_idx": anchor,
                             "ts": _now_ts(),
                             "executed": [e["step"] for e in state.get("executed", [])
                                          if e["step"] in _STEP_ORDER]})
        prev = ""
        response = []
        for response in sess.bot.run(sess.messages):
            cur = _msg_text(response[-1])
            delta = cur[len(prev):] if cur.startswith(prev) else cur
            prev = cur
            if delta:
                q.put({"type": "token", "delta": delta})
        sess.msg_marks.append(len(sess.messages))
        sess.messages.extend(response)
        sess.display.append({"role": "assistant", "content": prev, "step_idx": anchor})
        q.put({"type": "done"})
    except Exception as e:
        # 协议 4.5/5.3:未知异常先落失败信封 errors/ 再回 error 事件;
        # 信封步名与 _run_status 同口径(初筛路由用分析信封名);run 已完成无当前步时锚定末步
        loc = locate_next(run_id)
        err_step = _err_step(loc) or _STEP_ORDER[-1]
        out = write_artifact(run_id, err_step, "server.py", params={"query": query}, status="error",
                             error={"code": "unknown_error", "message": str(e),
                                    "hint": f"检查入参与环境后重试{step_label(err_step)}"})
        q.put({"type": "error", "message": str(e), "out": out})
    finally:
        _save_session(sess)  # 单点落盘:覆盖通用工具早退分支与异常路径
        sess.lock.release()
        q.put(None)  # 结束哨兵


@app.post("/api/runs/{run_id}/chat")
def chat(run_id: str, query: str = Body(..., embed=True)):
    """流式对话(SSE):state→token*→done/error;同 run 串行,推进中返回 409"""
    _check_run_id(run_id)
    if not (ROOT / paths.run_config_path(run_id)).exists():
        raise HTTPException(status_code=404, detail=f"run 级 config 不存在:runs/{run_id}/config.json,先起 run 或核对 run_id")
    if not LLM_config["api_key"]:
        raise HTTPException(status_code=400, detail="缺少环境变量 DEEPSEEK_API_KEY,设置后重启 server")
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    if sess.bot is None:
        sess.bot = build_main_agent(LLM_config, run_id=run_id)  # run 归属:主 Agent usage 逐次落盘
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
    事件源:scheduler.advance 回调(step_start/step_end)+ 对话轮状态检索/终态;
    run 生命周期保留并随会话记忆落盘,重启后断点补发仍可用"""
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


#============== token 用量聚合(LLM 页签数据源) ===============

# 固定序:4 大类(主图 X 轴)与节点推理 5 节点(明细图 X 轴,按工作流先后);键与 llm_client.record_token_usage 同源
_TOKEN_CATEGORIES = ("param_parse", "tools_call", "node_infer", "other")
_TOKEN_NODES = ("column_role_infer", "clean_pre_analysis", "fst_pre_analysis", "final_pre_analysis",
                "shap_contrib_analysis")


@app.get("/api/runs/{run_id}/tokens")
def run_tokens(run_id: str):
    """run 级 token 用量聚合:事实源 runs/{run_id}/session/token_usage.json(逐次真实 API 调用记录),
    文件缺失视为零用量(mock_mode/未对话);返回总量+4 大类+节点推理 5 节点明细"""
    _check_run_id(run_id)
    path = ROOT / paths.session_dir(run_id) / "token_usage.json"
    records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def _zero():
        return {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    total = _zero()
    cats = {c: _zero() for c in _TOKEN_CATEGORIES}
    nodes = {n: _zero() for n in _TOKEN_NODES}
    for r in records:
        buckets = [total, cats[r["category"]]]
        if r.get("node"):
            buckets.append(nodes[r["node"]])
        for b in buckets:
            b["prompt_tokens"] += r["prompt_tokens"]
            b["completion_tokens"] += r["completion_tokens"]
            b["calls"] += 1
    return {"run_id": run_id, "total": total,
            "categories": [{"category": c, **cats[c]} for c in _TOKEN_CATEGORIES],
            "nodes": [{"node": n, **nodes[n]} for n in _TOKEN_NODES]}


#============== 模型切换(全局级,LLM 页签数据源) ===============

_UNIT_LABELS = {"main_agent": "主 Agent", "preprocess": "预处理 Agent", "analysis": "分析 Agent",
                "modeling": "建模 Agent", "param_parse": "入参解析"}  # 单位展示名(仅 UI 用)


@app.get("/api/llm/models")
def llm_models():
    """各单位当前生效模型+候选清单+缺省模型:候选读 config/llm_candidates.json,
    生效模型=全局 override 优先、缺省回落 LLM_config 默认"""
    candidates = json.loads((ROOT / "config" / "llm_candidates.json").read_text(encoding="utf-8"))["models"]
    return {"default": LLM_config["model"], "candidates": candidates,
            "units": [{"unit": u, "label": _UNIT_LABELS[u], "model": resolve_model(u)} for u in LLM_UNITS]}


@app.put("/api/llm/models")
def set_llm_models(models: dict = Body(..., embed=True)):
    """保存全局模型 override(整体替换):校验单位键与模型名非空→原子写→失效各 run bot 缓存。
    历史在 sess.messages,下轮对话懒重建即换新模型;自定义模型名合法性由真实 API 调用暴露"""
    if not isinstance(models, dict) or not models:
        raise HTTPException(status_code=400, detail="models 须为非空对象 {单位键: 模型名}")
    for unit, name in models.items():
        if unit not in LLM_UNITS:
            raise HTTPException(status_code=400, detail=f"非法单位键:{unit}")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail=f"模型名须为非空字符串:{unit}")
    write_model_overrides({u: models[u].strip() for u in models})
    with _sessions_lock:
        for sess in _sessions.values():
            sess.bot = None  # 懒重建:下轮对话按新 override 装配
    return {"ok": True}


#============== 决策确认与失败重试(T5,契约见 AGENT/main_agent.md「决策点结构化确认契约」) ===============

ROLE_ENUM = ("test_id", "id_number", "ds", "mobile", "target", "month", "feature", "exclude")
JOIN_KEY_ENUM = ("not_key", "x_join_x", "y_join_x", "x_join_x+y_join_x")
LOCKED_ROLES = tuple(r for r in ROLE_ENUM if r not in ("feature", "exclude"))  # 新列名锁定 {ROLE}_COL 大写,同源同改


def _bad_param(msg):
    """schema 校验失败统一 400 invalid_param;server 不生成默认值(禁代填)"""
    raise HTTPException(status_code=400, detail=f"invalid_param:{msg}")


def _load_run_config(run_id):
    path = ROOT / paths.run_config_path(run_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"run 级 config 不存在:runs/{run_id}/config.json")
    return path, json.loads(path.read_text(encoding="utf-8"))


def _write_envelope(run_id, step, env):
    """确认写回:原信封整体更新(保留 run_id/tool/timestamp/params 等原字段)"""
    path = ROOT / paths.artifact_path(run_id, f"{run_id}_{step}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/api/runs/{run_id}/config")
def run_config(run_id: str):
    """run 级 config 只读(确认卡预填:fst 阈值表 screen_rules、超参 search_space 键);
    locked_roles:新列名锁定 {ROLE}_COL 大写的角色(前端角色卡锁定编辑,与 _merge_role_rows 同源)"""
    _check_run_id(run_id)
    _, cfg = _load_run_config(run_id)
    return {"run_id": run_id, "config": cfg, "locked_roles": list(LOCKED_ROLES)}


def _merge_role_rows(run_id, decisions):
    """角色行校验+内存合并(确认写回与拼表前预检共用,不落盘):
    decisions.column_roles 按(file_key,column)全量合并,保留 suspect/basis,
    改动行 source=user_modified;非 feature/exclude 角色新列名锁定 {ROLE}_COL 大写。返回 (env, rows)"""
    env = _read_envelope(run_id, "column_role_infer")
    rows = env["results"]["column_roles"]
    dec = decisions.get("column_roles")
    if not isinstance(dec, list) or len(dec) != len(rows):
        _bad_param("column_roles 须为列表且覆盖信封全部列")
    index = {(r["file_key"], r["column"]): r for r in rows}
    seen = set()
    for d in dec:
        if not isinstance(d, dict):
            _bad_param("column_roles 行须为对象")
        for k in ("file_key", "column", "role", "join_key", "new_name"):
            if k not in d:
                _bad_param(f"column_roles 行缺字段 {k}")
        key = (d["file_key"], d["column"])
        if key not in index or key in seen:
            _bad_param(f"column_roles 行键非法或重复:{key}")
        seen.add(key)
        if d["role"] not in ROLE_ENUM:
            _bad_param(f"role 非法:{d['role']}(8 值枚举)")
        if d["join_key"] not in JOIN_KEY_ENUM:
            _bad_param(f"join_key 非法:{d['join_key']}")
        if not isinstance(d["new_name"], str) or not d["new_name"]:
            _bad_param("new_name 须为非空字符串")
    for d in dec:
        r = index[(d["file_key"], d["column"])]
        new_name = f"{d['role'].upper()}_COL" if d["role"] in LOCKED_ROLES else d["new_name"]
        if (r["role"], r["join_key"], r["new_name"]) != (d["role"], d["join_key"], new_name):
            r["source"] = "user_modified"
        r.update(role=d["role"], join_key=d["join_key"], new_name=new_name)
    # data_y 行禁 x_join_x:标签表为左表基准,不参与 X 间连接(确认与预检共用本校验)
    _, cfg = _load_run_config(run_id)
    dy = cfg["data"].get("data_y")
    if dy:
        yfk = Path(dy).stem
        for r in rows:
            if r["file_key"] == yfk and "x_join_x" in r["join_key"]:
                _bad_param(f"data_y 行 {r['column']} 不允许 x_join_x 连接键")
    return env, rows


def _confirm_column_role_infer(run_id, decisions, cfg):
    """列角色推断(column_role_infer)确认写回(仅用户明文开始拼表前清洗触发):
    合并角色行后置 confirmed/user_confirmed,config column_mapping 按 new_name≠原始列名行生成,
    x_join_x_keys/y_join_x_keys 写回角色行解析键(最近一次预检解析的入参);
    target_col/month_col 取对应角色行锁定新列名,ds_cols 汇总 ds 行新列名,
    Y 无 month 角色且恰一条 ds 行时写回 month_derive_from=该行新列名,
    month_derive_from 非空时按 column_mapping 重映射为改名后列名"""
    env, rows = _merge_role_rows(run_id, decisions)
    env["results"]["phase"] = "confirmed"
    env["results"]["user_confirmed"] = True
    cfg["data"]["column_mapping"] = derive_column_mapping(rows)
    xk, yk = derive_join_keys(rows)
    cfg["data"]["x_join_x_keys"] = xk
    cfg["data"]["y_join_x_keys"] = yk
    for role, key in (("target", "target_col"), ("month", "month_col")):
        hit = next((r for r in rows if r["role"] == role), None)
        if hit:
            cfg["data"][key] = hit["new_name"]
    cfg["data"]["ds_cols"] = sorted({r["new_name"] for r in rows if r["role"] == "ds"})
    # Y 无 month 角色且恰一条 ds 行:确认写回 month_derive_from=该行新列名,供拼表前清洗派生月份
    if not any(r["role"] == "month" for r in rows):
        yfk = Path(cfg["data"]["data_y"]).stem
        yds = [r for r in rows if r["file_key"] == yfk and r["role"] == "ds"]
        if len(yds) == 1:
            cfg["data"]["month_derive_from"] = yds[0]["new_name"]
    src = cfg["data"].get("month_derive_from")
    if src:
        ymap = cfg["data"]["column_mapping"].get(Path(cfg["data"]["data_y"]).stem, {})
        cfg["data"]["month_derive_from"] = ymap.get(src, src)
    _write_envelope(run_id, "column_role_infer", env)


def _confirm_pre_join_clean(run_id, decisions, cfg):
    """拼表前清洗(pre_join_clean)门前置特例:decisions.clean_values 逐行 {file_key,col,values,fill},
    须不重复且恰覆盖全部 feature 列(以 column_role_infer 确认信封为准,col=映射后新列名);
    values 为数值/字符串列表(空=不清洗),fill 为 null 或数值;
    写回 analysis_pre_join_clean 信封 user_confirmed=true,config data.clean_rules 整体替换"""
    rows = decisions.get("clean_values")
    if not isinstance(rows, list):
        _bad_param("clean_values 须为列表")
    renv = _read_envelope(run_id, "column_role_infer")
    feats = {(r["file_key"], r["new_name"]) for r in renv["results"]["column_roles"] if r["role"] == "feature"}
    keys = []
    for r in rows:
        if not isinstance(r, dict) or not {"file_key", "col", "values", "fill"} <= set(r):
            _bad_param("clean_values 行须为含 file_key/col/values/fill 四键的对象")
        keys.append((r["file_key"], r["col"]))
        if not isinstance(r["values"], list) or any(
                isinstance(v, bool) or not isinstance(v, (int, float, str)) for v in r["values"]):
            _bad_param("values 须为数值或字符串列表")
        fill = r["fill"]
        if fill is not None and (isinstance(fill, bool) or not isinstance(fill, (int, float))):
            _bad_param("fill 须为 null 或数值")
    if len(keys) != len(set(keys)) or set(keys) != feats:
        _bad_param("clean_values 须不重复且恰覆盖全部 feature 列")
    # 分析锁内读-改-写:与异步分析写回互斥;信封缺失建最小合法信封(确认不依赖分析返回)
    with analysis_lock(run_id):
        env = _read_envelope(run_id, "analysis_pre_join_clean")
        if env is None:
            env = {"run_id": run_id, "step": "pre_join_clean", "tool": "server.py",
                   "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "params": {}, "status": "success",
                   "results": {"user_confirmed": True}, "summary": {}}
        else:
            env["results"]["user_confirmed"] = True
        _write_envelope(run_id, "analysis_pre_join_clean", env)
    cfg["data"]["clean_rules"] = rows


def _confirm_fst_var_select(run_id, decisions, cfg):
    """规则初筛(fst_var_select)门前置特例:写回 analysis_fst_var_select 信封 user_confirmed=true,
    config screen_rules 整体替换为 decisions.screen_rules"""
    rules = decisions.get("screen_rules")
    if not isinstance(rules, list) or not rules:
        _bad_param("screen_rules 须为非空列表")
    for r in rules:
        if not isinstance(r, dict):
            _bad_param("screen_rules 行须为对象")
        for k in ("stat", "op", "value", "level"):
            if k not in r:
                _bad_param(f"screen_rules 行缺字段 {k}")
        if not isinstance(r["stat"], str) or not r["stat"]:
            _bad_param("stat 须为非空字符串")
        if r["op"] not in ("<=", ">="):
            _bad_param(f"op 非法:{r['op']}(<=/>=)")
        if isinstance(r["value"], bool) or not isinstance(r["value"], (int, float)):
            _bad_param("value 须为数值")
        if r["level"] not in ("exclude", "warn"):
            _bad_param(f"level 非法:{r['level']}(exclude/warn)")
    # 分析锁内读-改-写:与异步分析写回互斥;信封缺失建最小合法信封(确认不依赖分析返回)
    with analysis_lock(run_id):
        env = _read_envelope(run_id, "analysis_fst_var_select")
        if env is None:
            env = {"run_id": run_id, "step": "fst_var_select", "tool": "server.py",
                   "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "params": {}, "status": "success",
                   "results": {"user_confirmed": True}, "summary": {}}
        else:
            env["results"]["user_confirmed"] = True
        _write_envelope(run_id, "analysis_fst_var_select", env)
    cfg["screen_rules"] = rules


def _confirm_final_var_select(run_id, decisions, cfg):
    """指标终筛(final_var_select)门前置特例:decisions.manual_drop 为字符串列表、
    不重复且⊆分析信封 feature_stats 指标集(允许空列表=全保留);
    写回 analysis_final_var_select 信封 user_confirmed=true,
    config screen_options.manual_drop 整体替换"""
    drops = decisions.get("manual_drop")
    if not isinstance(drops, list) or any(not isinstance(f, str) or not f for f in drops):
        _bad_param("manual_drop 须为字符串列表")
    # 分析锁内读-改-写:与异步分析写回互斥;信封缺失时仅允许空 manual_drop(非空删除列表无法校验)
    with analysis_lock(run_id):
        env = _read_envelope(run_id, "analysis_final_var_select")
        if env is None:
            if drops:
                _bad_param("分析信封缺失,无法校验 manual_drop,请先分析或传空列表")
            env = {"run_id": run_id, "step": "final_var_select", "tool": "server.py",
                   "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "params": {}, "status": "success",
                   "results": {"feature_stats": [], "user_confirmed": True}, "summary": {}}
        else:
            feats = {row["feature"] for row in env["results"]["feature_stats"]}
            if len(drops) != len(set(drops)) or not set(drops) <= feats:
                _bad_param("manual_drop 须不重复且属于分析信封存活指标")
            env["results"]["user_confirmed"] = True
        _write_envelope(run_id, "analysis_final_var_select", env)
    cfg["screen_options"]["manual_drop"] = drops


def _confirm_hyperparam_choose(run_id, decisions, cfg):
    """超参挑选(hyperparam_choose):trial_id∈candidates,chosen_params 键=search_space 键"""
    env = _read_envelope(run_id, "hyperparam_choose")
    res = env["results"]
    trial_id = decisions.get("trial_id")
    chosen = decisions.get("chosen_params")
    cand_ids = {c["trial_id"] for c in res["candidates"]}
    if trial_id not in cand_ids:
        _bad_param(f"trial_id 不在 candidates:{trial_id}")
    keys = set(cfg["search"]["search_space"])
    if not isinstance(chosen, dict) or set(chosen) != keys:
        _bad_param("chosen_params 键须等于 config search.search_space 键")
    res.update(trial_id=trial_id, chosen_params=chosen, chosen_by="user", user_confirmed=True)
    _write_envelope(run_id, "hyperparam_choose", env)


_CONFIRM_HANDLERS = {
    "column_role_infer": _confirm_column_role_infer,
    "pre_join_clean": _confirm_pre_join_clean,
    "fst_var_select": _confirm_fst_var_select,
    "final_var_select": _confirm_final_var_select,
    "hyperparam_choose": _confirm_hyperparam_choose,
}


def _advance_bg(sess, run_id, dispatch_approved=True):
    """确认/重试后的后台推进线程:advance(on_event→events)+终态 state 事件;不走 LLM。
    dispatch_approved:confirm/retry 均用户显式触发视为放行,执行一步即停,后续步骤仍须调度门"""
    try:
        sess.events.emit({"type": "state_read_start"})
        state = advance(run_id, step_params=sess.step_params,
                        on_event=lambda e: _emit_step_event(sess, e),
                        required_params=REQUIRED_PARAMS,
                        dispatch_approved=dispatch_approved)
        state, queue_note = _consume_peek_queue(sess, run_id, state)
        if queue_note:
            sess.messages.append({"role": "user", "content": f"[系统注记] {queue_note}"})
            sess.notes.append((len(sess.messages) - 1, _STEP_ORDER.index("data_peek")))
        if state["state"] == "need_params":
            state["param_template"] = PARAM_TEMPLATES.get(state["step"])
        sess.events.emit({"type": "state_read_end"})
        _emit_state(sess, state)
    except Exception as e:
        sess.events.emit({"type": "advance_error", "message": str(e)})
    finally:
        sess.lock.release()


@app.post("/api/runs/{run_id}/confirm")
def confirm(run_id: str, step: str = Body(...), decisions: dict = Body(...)):
    """决策确认写回:门控 locate_next=paused 且 step 匹配(禁抢跑),否则 409;
    schema 校验失败 400(禁代填);写回信封+config 后后台线程触发 advance 继续 WORKFLOW"""
    _check_run_id(run_id)
    _load_run_config(run_id)
    if step not in _CONFIRM_HANDLERS:
        _bad_param(f"非决策步:{step}")
    loc = locate_next(run_id)
    if loc["state"] != "paused" or loc.get("step") != step:
        raise HTTPException(status_code=409,
                            detail=f"禁抢跑:当前定位 {loc['state']}:{loc.get('step')},仅 paused 且 step 匹配可确认")
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    try:
        cfg_path, cfg = _load_run_config(run_id)
        _CONFIRM_HANDLERS[step](run_id, decisions, cfg)
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        sess.lock.release()
        raise
    # 系统注记入对话历史:下一轮 LLM 可见确认事实;不进本轮 LLM
    sess.messages.append({"role": "user",
                          "content": f"[系统注记] 用户已确认 {step_label(step)},user_confirmed=true,按 WORKFLOW 继续"})
    sess.notes.append((len(sess.messages) - 1, _STEP_ORDER.index(step)))
    sess.events.emit({"type": "confirmed", "step": step, "label": step_label(step)})
    threading.Thread(target=_advance_bg, args=(sess, run_id), daemon=True).start()
    return {"run_id": run_id, "step": step, "status": "confirmed"}


@app.post("/api/runs/{run_id}/role_precheck")
def role_precheck(run_id: str, decisions: dict = Body(..., embed=True)):
    """拼表前预检(列角色推断确认卡,只读不写回):校验合并角色行 → 解析 xk/yk 与 column_mapping →
    tools/role_precheck.py 仅读键列预检;门控同确认(paused 且 step 匹配),可反复修改反复预检,
    信封/config 写回仅由确认端点执行"""
    _check_run_id(run_id)
    _, cfg = _load_run_config(run_id)
    loc = locate_next(run_id)
    if loc["state"] != "paused" or loc.get("step") != "column_role_infer":
        raise HTTPException(status_code=409,
                            detail=f"禁抢跑:当前定位 {loc['state']}:{loc.get('step')},仅列角色推断待确认可预检")
    _, rows = _merge_role_rows(run_id, decisions)
    xk, yk = derive_join_keys(rows)
    return {"run_id": run_id, "column_roles": rows, "x_keys": xk, "y_keys": yk,
            "column_mapping": derive_column_mapping(rows),
            "precheck": role_precheck_calc(cfg, rows)}


@app.post("/api/runs/{run_id}/retry")
def retry(run_id: str):
    """失败重试(用户触发):门控 locate_next=pending 且当前步失败信封存在,否则 409;
    前置分析路由时信封名用 analysis_{step}(_err_step);tool_missing/invalid_data 不自动重试"""
    _check_run_id(run_id)
    _load_run_config(run_id)
    loc = locate_next(run_id)
    if loc["state"] != "pending":
        raise HTTPException(status_code=409, detail=f"当前定位 {loc['state']},仅 pending 且失败可重试")
    err_step = _err_step(loc)
    if _read_error_envelope(run_id, err_step) is None:
        raise HTTPException(status_code=409, detail=f"当前步骤无失败信封:{step_label(err_step)},无需重试")
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    sess.events.emit({"type": "retry", "step": loc["step"], "label": step_label(loc["step"])})
    threading.Thread(target=_advance_bg, args=(sess, run_id, True), daemon=True).start()
    return {"run_id": run_id, "step": loc["step"], "status": "retrying"}


@app.post("/api/runs/{run_id}/analysis")
def trigger_analysis(run_id: str, step: str = Body(..., embed=True)):
    """异步辅助前置分析入口(重新分析):仅限清洗/初筛/终筛且 locate=paused+analysis_pending
    (分析信封缺失);分析进行中或分析信封已存在(含已确认,无 analysis_pending)返 409"""
    _check_run_id(run_id)
    _load_run_config(run_id)
    if step not in ("pre_join_clean", "fst_var_select", "final_var_select"):
        _bad_param("step 仅支持 pre_join_clean/fst_var_select/final_var_select")
    loc = locate_next(run_id)
    if not (loc["state"] == "paused" and loc.get("step") == step and loc.get("analysis_pending")):
        raise HTTPException(status_code=409,
                            detail="当前无需前置分析(非 paused、步骤不匹配或分析信封已存在)")
    sess = _get_session(run_id)
    if not _start_analysis(sess, run_id, step):
        raise HTTPException(status_code=409, detail="前置分析进行中")
    return {"run_id": run_id, "step": step, "status": "analyzing"}


#============== 对话回退(T6,步骤断点级;信封即事实源,scheduler 凭 locate_next 自然重定位) ===============

def _rollback_plan(run_id, step):
    """作废范围:目标步及下游 artifacts+errors 信封;目标≤清洗/初筛/终筛时对应 analysis 信封联删;
    目标=初筛时 stat_wide_merge 信封本体保留、仅删 results.waterfall 键(完成判定键)。
    csv 派生列与数据文件不清理(重跑时工具覆写)"""
    i = _STEP_ORDER.index(step)
    clean_i = _STEP_ORDER.index("pre_join_clean")
    fst_i = _STEP_ORDER.index("fst_var_select")
    final_i = _STEP_ORDER.index("final_var_select")
    will_delete, will_modify = [], []
    targets = (_STEP_ORDER[i:] + (["analysis_pre_join_clean"] if i <= clean_i else [])
               + (["analysis_fst_var_select"] if i <= fst_i else [])
               + (["analysis_final_var_select"] if i <= final_i else []))
    for s in targets:
        for rel in (paths.artifact_path(run_id, f"{run_id}_{s}.json"),
                    paths.error_path(run_id, f"{run_id}_{s}.json")):
            if (ROOT / rel).exists():
                will_delete.append(str(rel))
    if i == fst_i:
        env = _read_envelope(run_id, "stat_wide_merge")
        if env and "waterfall" in (env.get("results") or {}):
            will_modify.append({"path": str(paths.artifact_path(run_id, f"{run_id}_stat_wide_merge.json")),
                                "key": "results.waterfall"})
    return will_delete, will_modify


def _rollback_gate(run_id, step):
    """回退门控:step∈注册表(400);该步已完成才有可作废产物(409)"""
    _check_run_id(run_id)
    _load_run_config(run_id)
    if step not in _STEP_ORDER:
        _bad_param(f"非 WORKFLOW 步骤:{step}")
    if not _step_done(run_id, step):
        raise HTTPException(status_code=409, detail=f"{step_label(step)} 未完成,无可作废产物")


@app.get("/api/runs/{run_id}/rollback")
def rollback_preview(run_id: str, step: str):
    """回退预清单(只读):将删信封路径 + 将改键项,交用户确认后 POST 执行"""
    _rollback_gate(run_id, step)
    will_delete, will_modify = _rollback_plan(run_id, step)
    return {"run_id": run_id, "step": step, "label": step_label(step),
            "will_delete": will_delete, "will_modify": will_modify}


def _cut_display(sess, cut):
    """展示层截断:display/msg_marks 自 cut 起删,messages 按锚截断,notes 联删(轮级/步骤级回退共用)"""
    msg_cut = sess.msg_marks[cut]
    del sess.display[cut:]
    del sess.msg_marks[cut:]
    del sess.messages[msg_cut:]
    sess.notes = [(idx, s) for idx, s in sess.notes if idx < msg_cut]


def _truncate_session(sess, i):
    """对话展示层回撤:首个锚≥目标序的展示条目起截断 display/messages;
    无锚达标时仅联删步序≥目标的 confirm 注记(后台推进不产生展示条目)"""
    cut = next((k for k, d in enumerate(sess.display)
                if d.get("step_idx") is not None and d["step_idx"] >= i), None)
    if cut is not None:
        _cut_display(sess, cut)
    else:
        for idx, s in sorted(sess.notes, reverse=True):
            if s >= i:
                del sess.messages[idx]
        sess.notes = [(idx, s) for idx, s in sess.notes if s < i]


def _apply_rollback_plan(will_delete, will_modify):
    """执行作废清单:删信封文件 + 删 stat_wide_merge 信封 results.waterfall 键(步骤级/轮级回退共用)"""
    for rel in will_delete:
        (ROOT / rel).unlink()
    for m in will_modify:
        env = json.loads((ROOT / m["path"]).read_text(encoding="utf-8"))
        del env["results"]["waterfall"]
        (ROOT / m["path"]).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


@app.post("/api/runs/{run_id}/rollback")
def rollback(run_id: str, step: str = Body(..., embed=True)):
    """执行回退:删目标步及下游信封(初筛特例删 waterfall 键)+对话回撤;
    不自动推进——scheduler 凭 locate_next 自然重定位,下一轮对话/重试继续"""
    _rollback_gate(run_id, step)
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    try:
        will_delete, will_modify = _rollback_plan(run_id, step)
        _apply_rollback_plan(will_delete, will_modify)
        _truncate_session(sess, _STEP_ORDER.index(step))
        _save_session(sess)  # 回撤后立即落盘,重启不复活已截断历史
    finally:
        sess.lock.release()
    sess.events.emit({"type": "rollback", "step": step, "label": step_label(step)})
    return {"run_id": run_id, "step": step, "status": "rolled_back",
            "deleted": will_delete, "modified": will_modify, "locate": locate_next(run_id)}


#============== 用户消息删除与轮级回退(气泡悬停工具栏;信封即事实源,与工作流级回退并存) ===============

def _check_user_index(sess, index):
    """消息级操作入口校验:index 合法且为 user 展示条目(400)"""
    if not (0 <= index < len(sess.display)) or sess.display[index]["role"] != "user":
        raise HTTPException(status_code=400, detail=f"index 非法或非用户消息条目:{index}")


def _display_end(sess, index):
    """成对范围终点:下一 user 条目下标,无则 display 末尾"""
    return next((k for k in range(index + 1, len(sess.display))
                 if sess.display[k]["role"] == "user"), len(sess.display))


@app.get("/api/runs/{run_id}/messages/{index}/delete_preview")
def delete_preview(run_id: str, index: int):
    """删除预清单(只读):成对范围条数+逐条角色/内容摘要;范围口径与 DELETE 同源(_display_end)"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    _check_user_index(sess, index)
    end = _display_end(sess, index)
    items = [{"role": d["role"],
              "summary": d["content"][:60] + ("…" if len(d["content"]) > 60 else "")}
             for d in sess.display[index:end]]
    return {"run_id": run_id, "index": index, "removed": end - index, "items": items}


@app.delete("/api/runs/{run_id}/messages/{index}")
def delete_message(run_id: str, index: int):
    """删除用户消息(成对):该 user 条目起至下一 user 条目前,含助手回复与系统注记;
    display/msg_marks/messages 同步删,后续锚平移,notes 区间内删、区间后平移;不动信封"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    try:
        _check_user_index(sess, index)
        end = _display_end(sess, index)
        msg_start = sess.msg_marks[index]
        msg_end = sess.msg_marks[end] if end < len(sess.display) else len(sess.messages)
        removed_msgs = msg_end - msg_start
        del sess.display[index:end]
        del sess.msg_marks[index:end]
        del sess.messages[msg_start:msg_end]
        sess.msg_marks = sess.msg_marks[:index] + [m - removed_msgs for m in sess.msg_marks[index:]]
        sess.notes = [(idx - removed_msgs if idx >= msg_end else idx, s)
                      for idx, s in sess.notes if not (msg_start <= idx < msg_end)]
        _save_session(sess)
    finally:
        sess.lock.release()
    return {"run_id": run_id, "index": index, "removed": end - index}


def _turn_rollback_target(sess, index):
    """轮级回退目标:该轮 executed 中注册表序最小步(空则纯对话轮 None);
    存量条目无 executed 键不支持轮级回退(409)"""
    _check_user_index(sess, index)
    m = sess.display[index]
    if "executed" not in m:
        raise HTTPException(status_code=409, detail="该消息为存量条目(无执行记录),不支持轮级回退,可用删除")
    steps = [s for s in m["executed"] if s in _STEP_ORDER]
    return min(steps, key=_STEP_ORDER.index) if steps else None


@app.get("/api/runs/{run_id}/turn_rollback")
def turn_rollback_preview(run_id: str, index: int):
    """轮级回退预清单(只读):截断条数+目标步及下游作废信封;
    无 _step_done 门控——失败轮也可回退(失败信封同在作废范围)"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    target = _turn_rollback_target(sess, index)
    will_delete, will_modify = _rollback_plan(run_id, target) if target else ([], [])
    return {"run_id": run_id, "index": index, "step": target,
            "label": step_label(target) if target else None,
            "truncate": _display_end(sess, index) - index,
            "will_delete": will_delete, "will_modify": will_modify}


@app.post("/api/runs/{run_id}/turn_rollback")
def turn_rollback(run_id: str, index: int = Body(..., embed=True)):
    """执行轮级回退:目标步及全部下游信封作废(含后续轮产物)+对话截断至本轮发起前;
    纯对话轮仅截断对话;不自动推进,scheduler 凭 locate_next 自然重定位"""
    _check_run_id(run_id)
    sess = _get_session(run_id)
    target = _turn_rollback_target(sess, index)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    try:
        will_delete, will_modify = _rollback_plan(run_id, target) if target else ([], [])
        _apply_rollback_plan(will_delete, will_modify)
        _cut_display(sess, index)
        _save_session(sess)
    finally:
        sess.lock.release()
    sess.events.emit({"type": "rollback", "scope": "turn", "step": target,
                      "label": step_label(target) if target else None})
    return {"run_id": run_id, "index": index, "step": target, "status": "rolled_back",
            "deleted": will_delete, "modified": will_modify, "locate": locate_next(run_id)}


#============== run 删除(整 run 中间过程与最终结果,预清单→确认→执行,与回退同构) ===============

def _run_exists(run_id):
    """run 存在性单源(与 _scan_run_ids 同口径):runs/{run_id} 目录存在;
    run 级聚合后 config/信封/会话同目录,存在性天然单源"""
    return (ROOT / paths.run_dir(run_id)).exists()


def _delete_plan(run_id):
    """删除范围:runs/{run_id} 下全部文件(run 目录专属该 run,协议 5.1;
    含 .DS_Store 类杂物,否则残留阻塞目录移除),返回相对路径清单"""
    run_root = ROOT / paths.run_dir(run_id)
    if not run_root.exists():
        return []
    return [str(f.relative_to(ROOT)) for f in sorted(run_root.rglob("*")) if f.is_file()]


@app.get("/api/runs/{run_id}/delete")
def delete_preview(run_id: str):
    """删除预清单(只读):将删文件路径列表,交用户确认后 POST 执行"""
    _check_run_id(run_id)
    if not _run_exists(run_id):
        raise HTTPException(status_code=404, detail=f"run 不存在:{run_id}")
    return {"run_id": run_id, "will_delete": _delete_plan(run_id)}


@app.post("/api/runs/{run_id}/delete")
def delete_run(run_id: str):
    """执行删除:删 runs/{run_id} 整目录(产物/config/会话文件),会话内存一并清除;不可恢复"""
    _check_run_id(run_id)
    if not _run_exists(run_id):
        raise HTTPException(status_code=404, detail=f"run 不存在:{run_id}")
    sess = _get_session(run_id)
    if not sess.lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="本 run 正在推进中,等待当前轮完成")
    try:
        will_delete = _delete_plan(run_id)
        for rel in will_delete:
            (ROOT / rel).unlink()
        # 文件清空后整目录移除(含空子目录与期间再生杂物,链式原子执行)
        run_root = ROOT / paths.run_dir(run_id)
        if run_root.exists():
            shutil.rmtree(run_root)
        with _sessions_lock:
            _sessions.pop(run_id, None)
    finally:
        sess.lock.release()
    return {"run_id": run_id, "status": "deleted", "deleted": will_delete}


#============== run 重命名(显示别名:run_id/目录名/产物命名不变,仅界面展示) ===============

@app.post("/api/runs/{run_id}/rename")
def rename_run(run_id: str, payload: dict = Body(...)):
    """重命名:别名写 runs/{run_id}/session/run_meta.json,随 run 目录删除自动清理"""
    _check_run_id(run_id)
    if not _run_exists(run_id):
        raise HTTPException(status_code=404, detail=f"run 不存在:{run_id}")
    alias = str(payload.get("alias", "")).strip()
    if not alias or len(alias) > 50:
        raise HTTPException(status_code=400, detail="别名须非空且不超过 50 字符")
    path = ROOT / paths.run_meta_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"alias": alias}, ensure_ascii=False), encoding="utf-8")
    return {"run_id": run_id, "alias": alias}


#============== 快速回复(全局共享,跨 run;workspace/ 已 gitignore) ===============

QUICK_REPLIES_PATH = ROOT / "workspace" / "quick_replies.json"


@app.get("/api/quick_replies")
def get_quick_replies():
    """快速回复列表(数组序=显示序);文件不存在回空列表"""
    if not QUICK_REPLIES_PATH.exists():
        return {"replies": []}
    return {"replies": json.loads(QUICK_REPLIES_PATH.read_text(encoding="utf-8"))["replies"]}


@app.put("/api/quick_replies")
def put_quick_replies(payload: dict = Body(...)):
    """整体覆盖写:新建/编辑/删除/排序共用单一写端点;
    边界校验:replies 为列表,每项 id/text 非空字符串且 id 唯一;原子写 tmp+os.replace(同会话落盘惯例)"""
    replies = payload.get("replies")
    if not isinstance(replies, list):
        raise HTTPException(status_code=400, detail="replies 须为列表")
    seen = set()
    for r in replies:
        if (not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"].strip()
                or not isinstance(r.get("text"), str) or not r["text"].strip()):
            raise HTTPException(status_code=400, detail="快速回复项须含非空字符串 id 与 text")
        if r["id"] in seen:
            raise HTTPException(status_code=400, detail="快速回复 id 重复")
        seen.add(r["id"])
    QUICK_REPLIES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = QUICK_REPLIES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"replies": replies}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, QUICK_REPLIES_PATH)
    return {"replies": replies}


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
            children.append({"name": c.name, "path": rel, "type": "file", "size": c.stat().st_size})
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
def fs_preview(path: str, rows: int = 5):
    """文件预览:csv/xlsx 表头+前 rows 行表格(默认 5,上限 100;utf-8/逗号,空单元格→null),
    附 shape=[总数据行数,总列数](不含表头);
    json 信封整棵返回,前端树视图/表格切换;其余类型 utf-8 全文 text,前端滚动展示"""
    if not 1 <= rows <= 100:
        raise HTTPException(status_code=400, detail=f"非法 rows:{rows}(取值 1..100)")
    p = _safe_path(path)
    suffix = p.suffix.lower()
    if suffix in (".csv", ".xlsx"):
        try:
            if suffix == ".csv":
                df = pd.read_csv(p, nrows=rows, encoding="utf-8")
            else:
                df = pd.read_excel(p, nrows=rows)
        except pd.errors.EmptyDataError:
            raise HTTPException(status_code=400, detail=f"CSV 文件为空(无表头):{path}")
        # 总行数:csv 分块只读首列计数;xlsx read_only 模式取 max_row(减表头,下限 0)
        if suffix == ".csv":
            total_rows = sum(len(chunk) for chunk in
                             pd.read_csv(p, usecols=[0], chunksize=200000, encoding="utf-8"))
        else:
            wb = load_workbook(p, read_only=True)
            ws = wb.active
            total_rows = max(0, (ws.max_row or 0) - 1)
            total_cols = ws.max_column or 0
            wb.close()
        # to_json 统一处理 numpy 类型与 NaN→null,行数=min(rows, 数据行数)
        rows_out = json.loads(df.to_json(orient="values", force_ascii=False))
        shape = [total_rows, df.shape[1] if suffix == ".csv" else total_cols]
        return {"kind": "table", "name": p.name, "columns": [str(c) for c in df.columns],
                "rows": rows_out, "shape": shape}
    if suffix == ".json":
        return {"kind": "json", "name": p.name, "data": json.loads(p.read_text(encoding="utf-8"))}
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail=f"非 utf-8 文本,无法预览:{path}")
    return {"kind": "text", "name": p.name, "text": text}


@app.post("/api/fs/rename")
def fs_rename(payload: dict = Body(...)):
    """文件/目录重命名:仅限项目根内;新名非空、禁路径分隔符与 . / ..、禁改扩展名;目标已存在拒绝"""
    old_path = payload.get("old_path", "")
    new_name = (payload.get("new_name") or "").strip()
    src = (ROOT / old_path).resolve()
    if not src.is_relative_to(ROOT) or src == ROOT:
        raise HTTPException(status_code=403, detail="路径越界:仅允许项目根内文件或目录")
    if not src.exists():
        raise HTTPException(status_code=404, detail=f"文件或目录不存在:{old_path}")
    if not new_name or new_name in (".", "..") or "/" in new_name or "\\" in new_name:
        raise HTTPException(status_code=400, detail=f"非法新名称:{new_name}")
    if Path(new_name).suffix != src.suffix:
        raise HTTPException(status_code=400, detail="禁止修改扩展名")
    dst = src.with_name(new_name)
    if dst.exists():
        raise HTTPException(status_code=409, detail=f"目标已存在:{new_name}")
    os.rename(src, dst)
    return {"old_path": str(src.relative_to(ROOT)), "new_path": str(dst.relative_to(ROOT))}


@app.post("/api/fs/open")
def fs_open(payload: dict = Body(...)):
    """打开文件/目录:仅限项目根内;macOS open 命令——文件用默认应用、目录在 Finder 打开"""
    rel_path = payload.get("path", "")
    p = (ROOT / rel_path).resolve()
    if not p.is_relative_to(ROOT):
        raise HTTPException(status_code=403, detail="路径越界:仅允许项目根内文件或目录")
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"文件或目录不存在:{rel_path}")
    r = subprocess.run(["open", str(p)])
    if r.returncode != 0:
        raise HTTPException(status_code=500, detail=f"打开失败:{rel_path}")
    return {"path": str(p.relative_to(ROOT))}


#============== 入口 ===============

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8003)