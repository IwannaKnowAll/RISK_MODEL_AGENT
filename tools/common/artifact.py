# -*- coding: utf-8 -*-
# tools/common/artifact.py — JSON 信封落库与状态协议(AGENTS.md「工具调用协议」「产物落库协议」)
import json
import sys
import argparse
from datetime import datetime
from pathlib import Path

#============== 协议异常 ===============

class BusinessError(Exception):
    """业务失败 → status=error,退出码 2(已落库)。hint 给出用户可执行的下一步"""

    def __init__(self, message, hint, code=2):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


class InvalidDataError(Exception):
    """数据规范校验失败 → status=invalid_data,退出码 4(已落库)"""

    def __init__(self, message, hint, code=4):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code

#============== 信封落库 ===============

def write_artifact(run_id, step, tool, params, status, results=None, summary=None, error=None, out_dir="artifacts"):
    """写出统一信封 artifact,返回文件路径。step 用命名事实源英文名,如「data_peek」「bayes_search」。
    成功不产 artifact 的步骤(如 pre_join_clean)失败时信封落 errors/,不与 artifacts/ 冲突"""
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
        env["error"] = error or {"code": 1, "message": "未知错误", "hint": "检查工具日志"}
    out = Path(out_dir) / f"{run_id}_{step}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(out)


def print_status(out, status, summary, error=None):
    """stdout 只打印一行 JSON 状态,供 AGENT 解析(工具调用协议 4.3);
    失败时附 error:{code,message,hint},主 Agent 无需另读信封即可定位错因"""
    line = {"out": out, "status": status, "summary": summary}
    if error:
        line["error"] = error
    print(json.dumps(line, ensure_ascii=False))


def read_latest(run_id, step, out_dir="artifacts"):
    """按上游步骤英文名精确检索 artifacts/{run_id}_{step}.json(工具调用协议 4.2),返回信封 dict。
    缺失或上游非 success → BusinessError(退出码 2),hint 提示先执行/重跑上游步骤"""
    path = Path(out_dir) / f"{run_id}_{step}.json"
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


def cli_main(step, tool, func, param_keys=None, artifact=True, input_arg=False, fail_dir=None, switch_args=None):
    """工具 CLI 统一入口:解析 --config/--run-id → 执行 func(cfg, run_id) → 落库 + 状态行。
    退出码:0=成功、2=业务失败(已落库)、3=工具或依赖缺失、4=数据规范校验失败。
    异常映射:NotImplementedError/ImportError → tool_missing/3;InvalidDataError → invalid_data/4;
    BusinessError 及其他异常 → error/2。
    param_keys:本步入参的 cfg 键路径列表,落库 params 只记录函数入参(协议 5.2)。
    artifact=False(成功不产 artifact 的步骤,如 pre_join_clean):
      func 返回 (out_paths, summary),out_paths 为 cache 文件路径(str 或 list),成功只打印状态行不写信封;
      失败信封仍必须落库(协议 5.3),落 errors/ 目录,不与 artifacts/ 冲突。
    input_arg=True(一次一文件步骤,如 data_peek):增加必填 --input <路径>,
      func 签名为 func(cfg, run_id, input_path),params 额外记录 input 路径。
    fail_dir:失败信封目录,默认随 artifact(True→artifacts/,False→errors/);
      可显式指定(如 data_peek 成功产信封但失败落 errors/)
    switch_args:布尔开关名列表(如 ["precheck"]),注册 --<名> store_true,
      以同名 kwarg 传入 func 并记入 params"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    if input_arg:
        parser.add_argument("--input", required=True)
    for sw in switch_args or []:
        parser.add_argument(f"--{sw}", action="store_true")
    args = parser.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    params = _extract_params(cfg, param_keys)

    if input_arg:
        params["input"] = args.input
    for sw in switch_args or []:
        params[sw] = getattr(args, sw)
    if fail_dir is None:
        fail_dir = "artifacts" if artifact else "errors"
    try:
        sw_kwargs = {sw: getattr(args, sw) for sw in switch_args or []}
        results, summary = (func(cfg, args.run_id, args.input, **sw_kwargs) if input_arg
                            else func(cfg, args.run_id, **sw_kwargs))
    except (NotImplementedError, ImportError) as e:
        err = {"code": 3, "message": str(e), "hint": "补齐工具实现或安装依赖后再继续"}
        out = write_artifact(args.run_id, step, tool, params=params, status="tool_missing",
                             error=err, out_dir=fail_dir)
        print_status(out, "tool_missing", {}, err)
        sys.exit(3)
    except InvalidDataError as e:
        err = {"code": e.code, "message": e.message, "hint": e.hint}
        out = write_artifact(args.run_id, step, tool, params=params, status="invalid_data",
                             error=err, out_dir=fail_dir)
        print_status(out, "invalid_data", {}, err)
        sys.exit(4)
    except Exception as e:
        err = ({"code": e.code, "message": e.message, "hint": e.hint}
               if isinstance(e, BusinessError)
               else {"code": 2, "message": str(e), "hint": "检查输入数据与 config 后重跑本步"})
        out = write_artifact(args.run_id, step, tool, params=params, status="error",
                             error=err, out_dir=fail_dir)
        print_status(out, "error", {}, err)
        sys.exit(2)
    if artifact:
        out = write_artifact(args.run_id, step, tool, params=params, status="success",
                             results=results, summary=summary)
    else:
        out = results  # cache 文件路径,str 或 list
    print_status(out, "success", summary)
    sys.exit(0)