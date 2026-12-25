# -*- coding: utf-8 -*-
# agents/preprocess_agent.py — 预处理 Agent(数据接入,职责见 AGENT/preprocess_agent.md)
# 以 function 形式注册供主 Agent 调用;CLI 接线真实,列角色推断为 Agent 内 LLM 节点
import json
from pathlib import Path

import pandas as pd
from qwen_agent.tools.base import BaseTool, register_tool

from agents import llm_client
from agents.tool_runner import run_tool
from tools.common import paths
from tools.common.artifact import BusinessError, InvalidDataError, read_latest, write_artifact

# 列角色 8 值封闭枚举与确定性规则常量(口径见 AGENT/preprocess_agent.md「数据规范」4)
ROLE_ENUM = {"test_id", "id_number", "ds", "mobile", "target", "month", "feature", "exclude"}
CANONICAL_ID = ("test_id", "id_number", "mobile", "ds")  # 身份/日期规范名:连接键派生与 key_matrix 用
LLM_ROLES = ROLE_ENUM - {"exclude"}  # LLM 禁止输出 exclude,仅用户下拉选择
LOCKED_ROLES = ROLE_ENUM - {"feature", "exclude"}  # 新列名锁定 {ROLE}_COL 全大写,不可编辑

#============== function 注册 ===============

@register_tool("preprocess_agent")
class PreprocessAgent(BaseTool):
    description = "预处理 Agent:数据接入。step=data_peek 数据窥探(input 必传,单路径或路径列表,批量一次执行);step=column_role_infer 列角色推断(需用户确认,mode=manual 走人工通路);step=pre_join_clean 拼表前清洗(特殊值转nan/日期格式化,成功产 artifact);step=data_join 宽表连接(precheck/force 可选)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["data_peek", "column_role_infer", "pre_join_clean", "data_join"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 runs/{run_id}/config.json(run 级 config)"},
            "input": {"type": ["string", "array"], "items": {"type": "string"}, "description": "step=data_peek 必传:待窥探文件实际路径,单个路径字符串或路径列表(多文件批量一次执行),直传 --input"},
            "mode": {"type": "string", "enum": ["auto", "manual"], "description": "step=column_role_infer 可选:auto=内部 LLM 推断(默认,通路1);manual=用户人工指定,产空角色表(通路2)"},
            "data_y": {"type": "string", "description": "step=column_role_infer 首调必传:标签文件 file_key,按 peek 信封路径回写 run 级 config"},
            "data_x": {"type": "array", "items": {"type": "string"}, "description": "step=column_role_infer 可选:指标文件 file_key 列表,默认 peek 信封其余文件"},
            "precheck": {"type": "boolean", "description": "step=data_join 可选,默认 false;true 透传 --precheck 只做快速预检"},
            "force": {"type": "boolean", "description": "step=data_join 可选,默认 false;true 透传 --force 跳过预检正式连接(须用户对话明确继续)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config") or str(paths.run_config_path(run_id))
        if step == "data_peek":
            inp = p.get("input")
            if not inp:
                # 协议 4.5:缺参拦截由本 Agent 先落失败信封到 errors/,再返回统一状态行;主 Agent 只解析不重复落库
                out = write_artifact(
                    run_id, "data_peek", "tools/csv_peek.py", params={}, status="error",
                    error={"code": "missing_param",
                           "message": "data_peek 需要 input=待窥探文件实际路径(单个路径或路径列表)",
                           "hint": "请提供待窥探文件路径(csv_peek.py缺少input参数)"})
                return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
            from agents.scheduler import bad_param_type, bad_param_value  # 延迟导入:scheduler 导入链触发本模块注册,避免循环
            input_paths = [inp] if isinstance(inp, str) else inp
            if bad_param_type("data_peek", "input", inp) or not isinstance(input_paths, list) \
                    or any(not isinstance(x, str) or bad_param_value(x) for x in input_paths):
                # 协议 4.5:类型非法由本 Agent 拦截,先落失败信封再返回状态行(类型表单源 scheduler.PARAM_TYPES)
                out = write_artifact(
                    run_id, "data_peek", "tools/csv_peek.py", params=p, status="error",
                    error={"code": "invalid_param",
                           "message": "data_peek input 须为路径字符串或路径字符串列表(批量一次执行),元素须全为非占位路径",
                           "hint": "请登记单个文件路径或路径列表后重跑数据窥探(data_peek)"})
                return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
            return run_tool("tools/csv_peek.py", run_id, "data_peek", cfg, ["--input", *input_paths])
        if step == "column_role_infer":
            return self.column_role_infer(p)
        if step == "pre_join_clean":
            return run_tool("tools/data_clean.py", run_id, "pre_join_clean", cfg)
        if step == "data_join":
            extra = []
            if p.get("precheck"):
                extra.append("--precheck")
            if p.get("force"):
                extra.append("--force")
            return run_tool("tools/data_join.py", run_id, "data_join", cfg, extra or None)
        # 协议 4.5:未知步骤属非法入参,先落失败信封到 errors/ 再返回统一状态行
        out = write_artifact(
            run_id, step, "agents/preprocess_agent.py", params=p, status="error",
            error={"code": "invalid_param",
                   "message": f"未知步骤:{step}",
                   "hint": "step 须为 data_peek/column_role_infer/pre_join_clean/data_join 之一"})
        return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)

#============== 业务逻辑 ===============

    def column_role_infer(self, p):
        """列角色推断(column_role_infer,口径见 AGENT/preprocess_agent.md「步骤详细口径」):
        输入登记:首调必传 data_y(标签文件 file_key),可选 data_x(默认 peek 信封其余文件),
        按 peek 信封路径回写 run 级 config。
        通路1(默认 mode=auto)确定性覆盖优先,剩余列送内部 LLM 语义推断,字典缺失列标「疑似无关列」;
        通路2 mode=manual 产空角色表(role=null)供用户人工填写。
        产 phase=roles_pending 信封,等用户确认后由 webui server 写 config 并更新信封"""
        run_id = p["run_id"]
        cfg_path = p.get("config") or str(paths.run_config_path(run_id))
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        if cfg.get("mock_mode"):
            # MOCK 通路:确定性角色推断,协议与真实实现一致
            from tools.mocks.agent_mocks import column_role_infer_mock
            return column_role_infer_mock(p)
        try:
            results, summary = self._infer_roles(p, cfg, cfg_path)
        except InvalidDataError as e:
            out = write_artifact(
                run_id, "column_role_infer", "agents/preprocess_agent.py", params=p, status="invalid_data",
                error={"code": e.code, "message": e.message, "hint": e.hint})
            return json.dumps({"out": out, "status": "invalid_data", "summary": {}, "exit_code": 4}, ensure_ascii=False)
        except Exception as e:
            # 协议 4.5:业务失败先落失败信封到 errors/ 再返回统一状态行
            err = ({"code": e.code, "message": e.message, "hint": e.hint}
                   if isinstance(e, BusinessError)
                   else {"code": "business_error", "message": str(e),
                         "hint": "检查 LLM 服务、config 与输入数据后重跑列角色推断(column_role_infer)"})
            out = write_artifact(
                run_id, "column_role_infer", "agents/preprocess_agent.py", params=p, status="error",
                error=err)
            return json.dumps({"out": out, "status": "error", "summary": {}, "exit_code": 2}, ensure_ascii=False)
        out = write_artifact(run_id, "column_role_infer", "agents/preprocess_agent.py",
                             params=p, status="success", results=results, summary=summary)
        return json.dumps({"out": out, "status": "success", "summary": summary, "exit_code": 0}, ensure_ascii=False)

    def _infer_roles(self, p, cfg, cfg_path):
        """真实推断主流程:输入登记 → 字典/历史加载 → 确定性覆盖 + LLM → 角色表。返回 (results, summary)"""
        run_id = p["run_id"]
        peek = read_latest(run_id, "data_peek")["results"]
        data_y = p.get("data_y")
        if not data_y:
            raise BusinessError(
                "column_role_infer 首调必传 data_y(标签文件 file_key)",
                "请提供标签文件 file_key,已窥探:" + "、".join(peek), code="missing_param")
        d = cfg["data"]
        dict_key = Path(d.get("dict_file") or "").stem
        data_x = p.get("data_x") or [k for k in peek if k not in (data_y, dict_key)]
        unknown = [k for k in data_x + [data_y] if k not in peek]
        if unknown:
            raise BusinessError(
                f"file_key 未窥探:{unknown}",
                "先对相应文件执行数据窥探(data_peek),已窥探:" + "、".join(peek), code="invalid_param")
        # 输入登记:按 peek 信封路径回写 run 级 config
        d["data_x"] = [peek[k]["path"] for k in data_x]
        d["data_y"] = peek[data_y]["path"]
        Path(cfg_path).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        if p.get("mode") == "manual":
            # 通路2:空角色表,全部待用户人工指定
            roles = [{"file_key": fk, "column": col, "role": None, "join_key": "not_key",
                      "new_name": col, "suspect": False, "basis": "通路2:待用户人工指定", "source": "inferred"}
                     for fk in data_x + [data_y] for col in peek[fk]["columns"]]
        else:
            dict_map = self._load_dict(d)
            history = self._load_history(run_id)
            # 确定性覆盖优先,剩余 pending 列送 LLM
            pending = [{"file_key": fk, "column": col}
                       for fk in data_x + [data_y] for col in peek[fk]["columns"]
                       if self._deterministic_role(col, fk, data_y, d, dict_map) is None]
            llm_ans = self._llm_roles(cfg, peek, dict_map, history, pending, run_id) if pending else {}
            roles = []
            for fk in data_x + [data_y]:
                for col in peek[fk]["columns"]:
                    det = self._deterministic_role(col, fk, data_y, d, dict_map)
                    if det is not None:
                        role, basis = det
                    else:
                        ans = llm_ans.get((fk, col)) or {}
                        role = ans.get("role")
                        # 非法 role/含 exclude/缺失/文件约束违反 → 兜底 X→feature、Y→target
                        if (role not in LLM_ROLES
                                or (role in ("target", "month") and fk != data_y)
                                or (role == "feature" and fk == data_y)):
                            role = "target" if fk == data_y else "feature"
                            basis = f"LLM 判不出或非法,兜底 {role}"
                        else:
                            basis = ans.get("basis") or "LLM 语义推断"
                    # 新列名确定性:非 feature/exclude 角色锁定 {ROLE}_COL 大写,其余原始列名
                    new_name = f"{role.upper()}_COL" if role in LOCKED_ROLES else col
                    # 连接键确定性:身份/日期角色且新列名命中 config 连接键 → 组合枚举
                    jk = "not_key"
                    if role in CANONICAL_ID:
                        # data_y 行禁 x_join_x:标签表为左表基准,不参与 X 间连接
                        parts = (["x_join_x"] if new_name in (d.get("x_join_x_keys") or []) and fk != data_y else []) + \
                                (["y_join_x"] if new_name in (d.get("y_join_x_keys") or []) else [])
                        jk = "+".join(parts) or "not_key"
                    suspect = (fk in data_x and dict_map is not None
                               and col not in dict_map and role == "feature")
                    roles.append({"file_key": fk, "column": col, "role": role, "join_key": jk,
                                  "new_name": new_name, "suspect": suspect, "basis": basis, "source": "inferred"})
        # 文件×键可用性矩阵:由角色表确定性派生(元数据整理非计算),供确认卡辅助展示
        key_matrix = {fk: {k: any(r["file_key"] == fk and r["role"] == k for r in roles)
                           for k in CANONICAL_ID}
                      for fk in data_x + [data_y]}
        results = {"phase": "roles_pending", "column_roles": roles, "key_matrix": key_matrix,
                   "user_confirmed": False}
        summary = {"files": len(data_x) + 1, "columns": len(roles),
                   "features": sum(r["role"] == "feature" for r in roles)}
        return results, summary

    @staticmethod
    def _deterministic_role(col, fk, data_y, d, dict_map):
        """确定性覆盖优先级:列名命中规范名→角色 > config target_col/month_col 命中(仅 Y) >
        data_X 字典成员→feature;未命中返回 None 交 LLM"""
        if col in CANONICAL_ID:
            return col, "列名命中规范名"
        if col == "month" and fk == data_y:
            return "month", "列名命中规范名 month(仅 data_Y)"
        if fk == data_y and col == d.get("target_col"):
            return "target", "命中 config target_col"
        if fk == data_y and col == d.get("month_col"):
            return "month", "命中 config month_col"
        if fk != data_y and dict_map is not None and col in dict_map:
            return "feature", "命中指标字典"
        return None

    @staticmethod
    def _load_dict(d):
        """加载指标字典 名称→含义 映射;dict_name_col/dict_desc_col 未配置视为无字典返回 None"""
        if not (d.get("dict_name_col") and d.get("dict_desc_col")):
            return None
        dp = Path(d.get("dict_file") or "")
        if not dp.exists():
            raise InvalidDataError(f"指标字典文件不存在: {dp}", "检查 config data.dict_file 路径后重跑")
        df = pd.read_csv(dp)
        for c in (d["dict_name_col"], d["dict_desc_col"]):
            if c not in df.columns:
                raise InvalidDataError(f"指标字典缺少列: {c}", "检查 config dict_name_col/dict_desc_col 后重跑")
        return dict(zip(df[d["dict_name_col"]].astype(str), df[d["dict_desc_col"]].astype(str)))

    @staticmethod
    def _load_history(run_id):
        """跨 run 历史确认记录:扫 runs/*/artifacts/*_column_role_infer.json(排除当前 run),
        user_confirmed=true,run_id 倒序,原始列名→role/新列名首见优先,仅取 8 值行"""
        history = {}
        suffix = "_column_role_infer.json"
        for f in sorted(Path(paths.RUNS_DIR).glob(f"*/artifacts/*{suffix}"), reverse=True):
            if f.parent.parent.name == run_id:
                continue
            env = json.loads(f.read_text(encoding="utf-8"))
            res = env.get("results") or {}
            if env.get("status") != "success" or not res.get("user_confirmed"):
                continue
            for r in res.get("column_roles", []):
                if r.get("role") in ROLE_ENUM:
                    history.setdefault(r["column"], {"role": r["role"], "new_name": r.get("new_name")})
        return history

    @staticmethod
    def _llm_roles(cfg, peek, dict_map, history, pending, run_id=None):
        """填充 run 级 prompt 模板调内部 LLM,输出 (file_key,column)→行 映射;
        解析失败重试 ≤ max_retries,重试尽 → business_error;run_id 非空则 token 用量记入该 run"""
        d = cfg["data"]
        prompt = cfg["prompts"]["column_role_infer"]
        for ph, val in (
                ("{peek}", json.dumps(peek, ensure_ascii=False)),
                ("{dict}", json.dumps(dict_map, ensure_ascii=False) if dict_map is not None else "未配置字典"),
                ("{history}", json.dumps(history, ensure_ascii=False) if history else "无"),
                ("{x_keys}", json.dumps(d.get("x_join_x_keys") or [], ensure_ascii=False)),
                ("{y_keys}", json.dumps(d.get("y_join_x_keys") or [], ensure_ascii=False)),
                ("{pending}", json.dumps(pending, ensure_ascii=False))):
            prompt = prompt.replace(ph, val)
        max_retries = int(cfg.get("max_retries", 2))
        last_err = None
        for _ in range(max_retries + 1):
            text = llm_client.call_llm([{"role": "user", "content": prompt}],
                                       run_id=run_id, category="node_infer", node="column_role_infer")
            try:
                # 容忍代码围栏等包裹:截取首个 [ 到末个 ] 的 JSON 数组
                rows = json.loads(text[text.find("["):text.rfind("]") + 1])
                if not isinstance(rows, list):
                    raise ValueError("LLM 输出不是 JSON 数组")
                return {(r["file_key"], r["column"]): r for r in rows
                        if isinstance(r, dict) and "file_key" in r and "column" in r}
            except (ValueError, KeyError, TypeError) as e:
                last_err = e
        raise BusinessError(
            f"LLM 输出解析失败(重试 {max_retries} 次后仍非法): {last_err}",
            "检查 LLM 服务与 prompts.column_role_infer 模板后重跑列角色推断(column_role_infer)")