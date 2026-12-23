# -*- coding: utf-8 -*-
# tools/common/artifact.py — JSON 信封落库与状态协议(AGENTS.md「工具调用协议」「产物落库协议」)
import json
import sys
import argparse
import threading
from datetime import datetime
from pathlib import Path

from common import paths

#============== 协议异常 ===============

class BusinessError(Exception):
    """业务失败 → status=error,退出码 2(已落库)。hint 给出用户可执行的下一步"""

    def __init__(self, message, hint, code="business_error"):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


class InvalidDataError(Exception):
    """数据规范校验失败 → status=invalid_data,退出码 4(已落库)"""

    def __init__(self, message, hint, code="invalid_data"):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code

#============== 信封落库 ===============

# 分析信封 per-run 可重入锁:异步分析写回与用户确认「读-改-写」串行化,防并发覆写竞态
_ANALYSIS_LOCKS = {}
_ANALYSIS_LOCKS_GUARD = threading.Lock()


def analysis_lock(run_id):
    """懒建并返回该 run 的分析信封可重入锁(RLock),同一线程可嵌套获取"""
    with _ANALYSIS_LOCKS_GUARD:
        if run_id not in _ANALYSIS_LOCKS:
            _ANALYSIS_LOCKS[run_id] = threading.RLock()
        return _ANALYSIS_LOCKS[run_id]


def write_artifact(run_id, step, tool, params, status, results=None, summary=None, error=None, name=None):
    """写出统一信封,返回文件路径。step 用命名事实源英文名,如「data_peek」「bayes_search」。
    落目录由 status 单源决定:success 落 runs/{run_id}/artifacts/;非 success 落 runs/{run_id}/errors/(协议 5.3)。
    name:自定义文件名(如分析文件「{run_id}_analysis_<步骤英文名>.json」,AGENTS 2.4),缺省「{run_id}_{step}.json」"""
    env = {
        "run_id": run_id,
        "step": step,
        "tool": tool,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "params": params,
        "status": status,
        "results": results if status == "success" else {},
        "summary": summary or {},
    }
    if status != "success":
        env["error"] = error or {"code": "unknown_error", "message": "未知错误", "hint": "检查工具日志"}
    base = paths.artifact_dir(run_id) if status == "success" else paths.error_dir(run_id)
    out = base / (name or f"{run_id}_{step}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    if status == "success" and name and name.startswith(f"{run_id}_analysis_"):
        # 防异步分析写回覆盖用户已确认标记:旧信封已确认则新 results 补写 user_confirmed=True
        with analysis_lock(run_id):
            if out.exists():
                old = json.loads(out.read_text(encoding="utf-8"))
                if (old.get("results") or {}).get("user_confirmed") is True:
                    env["results"] = {**(env["results"] or {}), "user_confirmed": True}
            out.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        out.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(out)


def print_status(out, status, summary):
    """stdout 只打印一行 JSON 状态,供 AGENT 解析(工具调用协议 4.3)"""
    print(json.dumps({"out": out, "status": status, "summary": summary}, ensure_ascii=False))


def read_latest(run_id, step):
    """按上游步骤英文名精确检索 runs/{run_id}/artifacts/{run_id}_{step}.json(工具调用协议 4.2),返回信封 dict。
    缺失或上游非 success → BusinessError(退出码 2),hint 提示先执行/重跑上游步骤"""
    path = paths.artifact_path(run_id, f"{run_id}_{step}.json")
    if not path.exists():
        raise BusinessError(
            message=f"上游产物缺失: {path}",
            hint=f"先执行上游步骤 {step} 后再重跑本步",
        )
    env = json.loads(path.read_text(encoding="utf-8"))
    if env.get("status") != "success":
        raise BusinessError(
            message=f"上游步骤 {step} 产物状态为 {env.get('status')},不可作为输入",
            hint=f"先重跑上游步骤 {step} 至 success",
        )
    return env

#============== CLI 统一骨架 ===============

def _extract_params(cfg, param_keys):
    """按 cfg 键路径(点号分隔,如「data.clean_rules」)抽取实际入参值;路径缺失记 null"""
    params = {}
    for key in param_keys or []:
        node = cfg
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                node = None
                break
        params[key] = node
    return params


def cli_main(step, tool, func, param_keys=None):
    """工具 CLI 统一入口:解析 --config/--run-id → 执行 func(cfg, run_id) → 落库 + 状态行。
    退出码:0=成功、2=业务失败(已落库)、3=工具或依赖缺失、4=数据规范校验失败。
    异常映射:NotImplementedError/ImportError → tool_missing/3;InvalidDataError → invalid_data/4;
    BusinessError 及其他异常 → error/2。
    param_keys:本步入参的 cfg 键路径列表,落库 params 只记录函数入参(协议 5.2)。
    成功信封落 runs/{run_id}/artifacts/,失败信封统一落 runs/{run_id}/errors/(协议 5.3)。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = _extract_params(cfg, param_keys)
    try:
        results, summary = func(cfg, args.run_id)
    except (NotImplementedError, ImportError) as e:
        out = write_artifact(args.run_id, step, tool, params=params, status="tool_missing",
                             error={"code": "tool_missing", "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"})
        print_status(out, "tool_missing", {})
        sys.exit(3)
    except InvalidDataError as e:
        out = write_artifact(args.run_id, step, tool, params=params, status="invalid_data",
                             error={"code": e.code, "message": e.message, "hint": e.hint})
        print_status(out, "invalid_data", {})
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": "business_error", "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, step, tool, params=params, status="error",
                             error=err)
        print_status(out, "error", {})
        sys.exit(2)
    out = write_artifact(args.run_id, step, tool, params=params, status="success",
                         results=results, summary=summary)
    print_status(out, "success", summary)
    sys.exit(0)