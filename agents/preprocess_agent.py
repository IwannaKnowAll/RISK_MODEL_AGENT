# -*- coding: utf-8 -*-
# agents/preprocess_agent.py — 预处理 Agent(阶段一 数据接入,职责见 AGENT/preprocess_agent.md)
# 以 function 形式注册供主 Agent 调用;column_role_infer 两阶段双通路在本文件实现(无计算,LLM 仅语义归属)
import csv
import json
from collections import Counter
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool, run_config_path
from tools.common.artifact import BusinessError, read_latest, write_artifact

CANON_NAMES = ["date", "id_number", "mobile", "user_name", "month"]  # 阶段A 仅有的 5 个规范名
ROLE_ENUM = ["id", "target", "month", "date", "feature", "exclude"]  # 阶段B 6 值封闭枚举
STEP = "column_role_infer"
TOOL_NAME = "agents/preprocess_agent.py"

#============== 公共辅助 ===============

def _file_key(path):
    """file_key = 文件名去扩展名(与 data_peek 信封同口径)"""
    return Path(path).stem


def _load_cfg(run_id):
    return json.loads(Path(run_config_path(run_id)).read_text(encoding="utf-8"))


def _save_cfg(run_id, cfg):
    Path(run_config_path(run_id)).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _data_files(cfg):
    """返回 (x_keys, y_key);data_x 兼容单路径字符串,列表化后天然支持多文件"""
    dx = cfg["data"]["data_x"]
    xs = [dx] if isinstance(dx, str) else dx
    return [_file_key(p) for p in xs], _file_key(cfg["data"]["data_y"])


def _mapped_columns(peek_results, file_key, mapping):
    """文件映射后列清单:[(原始列名, 新列名, dtype, 首行样本值)]"""
    r = peek_results[file_key]
    m = mapping.get(file_key, {})
    sample = (r.get("preview") or [{}])[0]
    return [(c["name"], m.get(c["name"], c["name"]), c["dtype"], sample.get(c["name"]))
            for c in r["columns"]]


def _status_line(out, status, summary, exit_code):
    """单行 JSON 状态,与 run_tool 返回同口径(供主 Agent 与前端 maybeConfirm 解析)"""
    return json.dumps({"out": out, "status": status, "summary": summary, "exit_code": exit_code},
                      ensure_ascii=False)

#============== function 注册 ===============

@register_tool("preprocess_agent")
class PreprocessAgent(BaseTool):
    description = "预处理 Agent:阶段一数据接入。step=list_files 文件清单(必传 input=目录实际路径,递归列出全部文件,返回 Markdown 表:文件名/层级/绝对路径;不落库,将 results.markdown 渲染给用户;辅助步骤,不入 WORKFLOW);step=data_peek 数据窥探(必传 input=文件实际路径,一次一文件,多文件分别调用);step=column_role_infer 列角色推断(两阶段:phase=mapping 列名规范化确认卡(默认,首调必传 data_y=标签文件 file_key,可选 data_x=指标文件 file_key 列表,默认 peek 其余文件,按 peek 回写 config)/phase=roles 角色推断表,mode=infer 内部 LLM 推断(默认)/mode=manual 用户人工指定空表;均需用户确认,返回 pending 信封后停止调度等确认卡,禁止自行填写映射/角色或抢跑下游);step=pre_join_clean 拼表前清洗(特殊值转nan/日期格式化,不落artifact);step=data_join 宽表连接"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["list_files", "data_peek", "column_role_infer", "pre_join_clean", "data_join"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 run 级 config/runs/{run_id}.json"},
            "input": {"type": "string", "description": "data_peek:待窥探文件实际路径(CSV/Parquet),一次一文件;list_files:待列出文件的目录实际路径;均由用户在对话中提供"},
            "phase": {"type": "string", "enum": ["mapping", "roles"], "description": "column_role_infer 专用:mapping=阶段A 列名规范化(默认);roles=阶段B 角色推断(阶段A 确认后由 server 固定续接,主 Agent 无需自行调用)"},
            "mode": {"type": "string", "enum": ["infer", "manual"], "description": "column_role_infer 专用:infer=通路1 内部 LLM 语义推断(默认);manual=通路2 用户人工指定(用户明确「我自己填」时传)"},
            "data_y": {"type": "string", "description": "column_role_infer phase=mapping 首调必传:标签文件 file_key(文件名去扩展名,须已 data_peek);按 peek 信封路径回写 config data.data_y"},
            "data_x": {"type": "array", "items": {"type": "string"}, "description": "column_role_infer phase=mapping 可选:指标文件 file_key 列表,默认 peek 信封除 data_y 外其余文件;按 peek 信封路径回写 config data.data_x"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config")
        if step == "list_files":
            if not p.get("input"):
                return json.dumps({"status": "error", "error": {
                    "code": 2, "message": "list_files 缺少 input 参数",
                    "hint": "传 input=目录实际路径;路径未知时向用户询问"}},
                    ensure_ascii=False)
            return run_tool("tools/common/list_files.py", run_id, cfg, input_path=p["input"])
        if step == "data_peek":
            if not p.get("input"):
                return json.dumps({"status": "error", "error": {
                    "code": 2, "message": "data_peek 缺少 input 参数",
                    "hint": "传 input=待窥探文件实际路径(CSV/Parquet),一次一文件;路径未知时向用户询问"}},
                    ensure_ascii=False)
            return run_tool("tools/csv_peek.py", run_id, cfg, input_path=p["input"])
        if step == "column_role_infer":
            return self.column_role_infer(p)
        if step == "pre_join_clean":
            return run_tool("tools/data_clean.py", run_id, cfg)
        if step == "data_join":
            return run_tool("tools/data_join.py", run_id, cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 列角色推断:两阶段产表 ===============

    def column_role_infer(self, p):
        """两阶段决策点产表(无计算):phase=mapping 产映射待确认信封;
        phase=roles 产角色推断表(mode=infer LLM 语义推断 / mode=manual 空表)。
        确认写 config 由模块级 confirm_mapping/confirm_roles 承接(server 结构化分流调用)"""
        run_id = p["run_id"]
        phase, mode = p.get("phase", "mapping"), p.get("mode", "infer")
        params = {"phase": phase, "mode": mode}
        if p.get("data_y"):
            params["data_y"] = p["data_y"]
        if p.get("data_x"):
            params["data_x"] = p["data_x"]
        try:
            if phase == "mapping":
                results, summary = self._mapping_pending(run_id, p)
            elif phase == "roles":
                results, summary = self._roles_pending(run_id, mode)
            else:
                raise BusinessError(f"未知 phase:{phase}", "phase 取 mapping 或 roles")
        except Exception as e:
            err = ({"code": e.code, "message": e.message, "hint": e.hint}
                   if isinstance(e, BusinessError)
                   else {"code": 2, "message": str(e), "hint": "检查数据窥探产物与 config 后重跑本步"})
            out = write_artifact(run_id, STEP, TOOL_NAME, params, "error", error=err)
            return _status_line(out, "error", {}, 2)
        out = write_artifact(run_id, STEP, TOOL_NAME, params, "success", results=results, summary=summary)
        return _status_line(out, "success", summary, 0)

    def _mapping_pending(self, run_id, p):
        """阶段A:首调传 data_y(可选 data_x)按 peek 登记输入路径回写 config;
        未传且 config 未登记 → missing_param 引导;校验后产映射待确认信封(全列清单前端直读 peek 信封)"""
        peek = read_latest(run_id, "data_peek")["results"]
        cfg = _load_cfg(run_id)
        y_key = p.get("data_y")
        if y_key:
            x_keys = p.get("data_x")
            if x_keys is None:
                x_keys = [k for k in peek if k != y_key]
            if not isinstance(x_keys, list) or not all(isinstance(k, str) for k in x_keys):
                raise BusinessError("data_x 须为 file_key 字符串列表",
                                    f"传 data_x=[指标文件 file_key...];已窥探 file_key:{sorted(peek)}",
                                    code="invalid_param")
            if y_key in x_keys:
                raise BusinessError(f"data_y({y_key})不可同时出现在 data_x",
                                    "data_x 仅含指标文件 file_key", code="invalid_param")
            missing = [k for k in x_keys + [y_key] if k not in peek]
            if missing:
                raise BusinessError(f"指定的 file_key 未窥探:{missing}",
                                    f"先对缺失文件执行数据窥探(data_peek);已窥探 file_key:{sorted(peek)}",
                                    code="invalid_param")
            cfg["data"]["data_x"] = [peek[k]["path"] for k in x_keys]
            cfg["data"]["data_y"] = peek[y_key]["path"]
            _save_cfg(run_id, cfg)
        else:
            x_keys, y_key = _data_files(cfg)
            missing = [k for k in x_keys + [y_key] if k not in peek]
            if missing:
                raise BusinessError(f"config 未登记输入文件,数据窥探缺少文件:{missing}",
                                    f"传 data_y=标签文件 file_key(可选 data_x=指标文件 file_key 列表)指定输入;"
                                    f"已窥探 file_key:{sorted(peek)}",
                                    code="missing_param")
        keys = x_keys + [y_key]
        results = {"phase": "mapping_pending", "column_mapping": {}, "column_roles": [],
                   "user_confirmed": False}
        summary = {"files": keys, "n_columns": sum(len(peek[k]["columns"]) for k in keys)}
        return results, summary

    def _roles_pending(self, run_id, mode):
        """阶段B:按已确认 column_mapping 取改名后列名,双通路产角色表"""
        env = read_latest(run_id, STEP)
        if env["results"].get("phase") == "mapping_pending":
            raise BusinessError("阶段A 列名映射尚未确认", "先在映射确认卡确认列名映射")
        cfg = _load_cfg(run_id)
        peek = read_latest(run_id, "data_peek")["results"]
        mapping = cfg["data"].get("column_mapping") or {}
        x_keys, y_key = _data_files(cfg)
        files = {k: _mapped_columns(peek, k, mapping) for k in x_keys + [y_key]}
        if mode == "manual":
            rows = [{"file_key": k, "column": new, "role": None, "is_join_key": False,
                     "suspect": False, "basis": "待用户指定", "source": "inferred"}
                    for k, cols in files.items() for (_, new, _, _) in cols]
            naming_rules = []
        else:
            rows, naming_rules = self._infer_roles(cfg, files, y_key, self._load_dict(cfg))
        rows.sort(key=lambda r: not r["suspect"])  # 疑似无关列置顶(稳定排序保留文件序)
        results = {"phase": "roles_pending", "column_mapping": mapping, "column_roles": rows,
                   "naming_rules": naming_rules, "user_confirmed": False}
        summary = {"n_columns": len(rows), "n_suspect": sum(r["suspect"] for r in rows), "mode": mode}
        return results, summary

    def _load_dict(self, cfg):
        """读指标字典 {指标名:中文含义};列名键缺失 → missing_param"""
        d = cfg["data"]
        if not d.get("dict_name_col") or not d.get("dict_desc_col"):
            raise BusinessError("config 缺少 dict_name_col/dict_desc_col",
                                "指定指标字典的指标名列与中文含义列后重跑", code="missing_param")
        p = Path(d["dict_file"])
        if not p.exists():
            raise BusinessError(f"指标字典不存在:{p}", "确认 config data.dict_file 路径")
        with open(p, newline="", encoding="utf-8") as f:
            return {r[d["dict_name_col"]]: r[d["dict_desc_col"]] for r in csv.DictReader(f)}

    def _infer_roles(self, cfg, files, y_key, dict_map):
        """通路1:内部 LLM 总结列名规则 + 逐列语义归属,代码确定性覆盖(规范名/config 命中/字典成员)"""
        from qwen_agent.llm import get_chat_model
        from main import LLM_config  # 函数内懒 import,防循环依赖
        if not LLM_config.get("api_key"):
            raise BusinessError("缺少环境变量 DEEPSEEK_API_KEY",
                                "设置后重跑;或 mode=manual 走人工指定通路", code="missing_param")
        dd = cfg["data"]
        lines = []
        for k, cols in files.items():
            side = "data_Y" if k == y_key else "data_X"
            for orig, new, dtype, sample in cols:
                desc = dict_map.get(orig) or dict_map.get(new)
                lines.append(f"{k}({side}) | 列名={new} | dtype={dtype} | 样本={sample!r} | "
                             + (f"字典含义={desc}" if desc else "字典缺失"))
        prompt = (
            "你是金融信贷风控数据管家。下面是各输入文件的列清单(列名/类型/首行样本/指标字典含义)。\n"
            "任务:1) 总结列名命名规则(前缀类/包含类/语义类);2) 将每列归属到封闭枚举 "
            "role∈{id,target,month,date,feature,exclude},每列附一句话依据 basis。\n"
            "约束:target/month 仅 data_Y;feature 仅 data_X 且列名应存在于指标字典;"
            "data_X 字典缺失且非身份/日期列 → exclude;身份证/手机号/姓名语义列归 id,日期语义归 date,"
            "月份语义在 data_Y 归 month、在 data_X 归 exclude。禁止任何数值计算,只凭列名语义/样本形态/字典含义判断。\n"
            '只输出 JSON:{"naming_rules":["..."],"columns":[{"file_key":"...","column":"...","role":"...","basis":"..."}]}\n'
            "列清单:\n" + "\n".join(lines))
        resp = None
        for chunk in get_chat_model(LLM_config).chat(messages=[{"role": "user", "content": prompt}]):
            resp = chunk  # use_raw_api 仅支持全量流式,取末帧完整响应
        text = resp[-1]["content"]
        if isinstance(text, list):
            text = "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in text)
        parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
        llm_rows = {(r["file_key"], r["column"]): r for r in parsed.get("columns", [])}
        join_keys, id_cols = set(dd.get("join_keys") or []), set(dd.get("id_cols") or [])
        rows = []
        for k, cols in files.items():
            is_y = k == y_key
            for orig, new, dtype, sample in cols:
                lr = llm_rows.get((k, new), {})
                role, basis = lr.get("role"), lr.get("basis", "LLM 语义归属")
                suspect = False
                in_dict = orig in dict_map or new in dict_map
                # 确定性覆盖:规范名 > config 命中 > 字典成员 > LLM 语义
                if new in ("id_number", "mobile", "user_name"):
                    role, basis = "id", f"规范名 {new}(身份列)"
                elif new == "date":
                    role, basis = "date", "规范名 date(日期列)"
                elif new == "month":
                    role, basis = ("month", "规范名 month(月份列)") if is_y else ("exclude", "data_X 月份类列不参与建模")
                elif is_y and new == dd.get("target_col"):
                    role, basis = "target", "命中 config target_col"
                elif is_y and new == dd.get("month_col"):
                    role, basis = "month", "命中 config month_col"
                elif new in join_keys or new in id_cols:
                    role, basis = "id", "命中 config join_keys/id_cols"
                elif not is_y and role in ("target", "month"):
                    role, basis = "exclude", "target/month 仅 data_Y 适用,data_X 同类列归无关"
                elif not is_y and in_dict:
                    role, basis = "feature", f"指标字典存在:{dict_map.get(orig) or dict_map.get(new)}"
                elif not is_y and role not in ("id", "date"):
                    role, suspect, basis = "exclude", True, "data_X 字典缺失列,疑似无关,待用户裁决"
                if role not in ROLE_ENUM:
                    role, suspect, basis = "exclude", True, "判不出角色,疑似无关,待用户裁决"
                if is_y and role == "feature":
                    role, basis = "exclude", "feature 仅 data_X 适用"
                rows.append({"file_key": k, "column": new, "role": role,
                             "is_join_key": role == "id" and new in join_keys,
                             "suspect": suspect, "basis": basis, "source": "inferred"})
        return rows, parsed.get("naming_rules", [])

#============== 确认写回(server [CONFIRM] 结构化分流调用,校验失败抛 ValueError → HTTP 400) ===============

def confirm_mapping(run_id, decisions):
    """阶段A 确认:校验列名映射 → 写 run 级 config data.column_mapping → 更新信封"""
    mapping = decisions.get("column_mapping")
    if not isinstance(mapping, dict):
        raise ValueError("decisions.column_mapping 须为 {file_key:{原始列名:新列名}}")
    env = read_latest(run_id, STEP)
    peek = read_latest(run_id, "data_peek")["results"]
    cfg = _load_cfg(run_id)
    x_keys, y_key = _data_files(cfg)
    problems, mapped = [], {}
    for k in x_keys + [y_key]:
        m = mapping.get(k, {})
        cols = [c["name"] for c in peek[k]["columns"]]
        for orig, new in m.items():
            if orig not in cols:
                problems.append(f"{k}:原始列不存在 {orig}")
            if not (new in CANON_NAMES or new.startswith(orig)):
                problems.append(f"{k}:{orig}→{new} 新名须为规范名({'/'.join(CANON_NAMES)})或以原列名为前缀(冲突后缀)")
            if new == "month" and k != y_key:
                problems.append(f"{k}:month 仅 data_Y 适用({orig}→{new})")
        names = [m.get(c, c) for c in cols]
        dup = sorted(n for n, c in Counter(names).items() if c > 1)
        if dup:
            problems.append(f"{k}:映射后列名重复 {dup}")
        if not ({"date", "id_number", "mobile"} & set(names)):
            problems.append(f"{k}:日期(date)/身份证(id_number)/手机号(mobile)至少其一,当前三者皆缺")
        mapped[k] = names
    seen = {}
    for k in x_keys:
        for n in mapped[k]:
            if n in CANON_NAMES:
                continue
            if n in seen and seen[n] != k:
                problems.append(f"跨 data_X 同名指标冲突:{n}({seen[n]} 与 {k}),请标注后缀")
            seen[n] = k
    if problems:
        raise ValueError(";".join(problems))
    cfg["data"]["column_mapping"] = mapping
    _save_cfg(run_id, cfg)
    env["results"].update({"phase": "roles_pending", "column_mapping": mapping,
                           "column_roles": [], "user_confirmed": False})
    write_artifact(run_id, STEP, TOOL_NAME, env["params"], "success",
                   results=env["results"], summary=env.get("summary"))
    return env


def confirm_roles(run_id, decisions):
    """阶段B 确认:校验角色表 → 写 run 级 config 落点 → 信封 phase=confirmed;
    改标行 source=user_modified,basis/suspect 沿用推断信封"""
    rows_in = decisions.get("column_roles")
    if not isinstance(rows_in, list) or not rows_in:
        raise ValueError("decisions.column_roles 须为非空列表")
    env = read_latest(run_id, STEP)
    if env["results"].get("phase") == "mapping_pending":
        raise ValueError("先确认阶段A 列名映射")
    peek = read_latest(run_id, "data_peek")["results"]
    cfg = _load_cfg(run_id)
    x_keys, y_key = _data_files(cfg)
    mapping = cfg["data"].get("column_mapping") or {}
    expected = {(k, new) for k in x_keys + [y_key]
                for (_, new, _, _) in _mapped_columns(peek, k, mapping)}
    got = {(r.get("file_key"), r.get("column")) for r in rows_in}
    if got != expected:
        raise ValueError(f"角色表须覆盖全部列且不新增:缺 {sorted(expected - got)},多 {sorted(got - expected)}")
    old = {(r["file_key"], r["column"]): r for r in env["results"].get("column_roles", [])}
    rows, problems = [], []
    for r in rows_in:
        k, col, role = r.get("file_key"), r.get("column"), r.get("role")
        if role not in ROLE_ENUM:
            problems.append(f"{k}.{col}:role 须为 {'/'.join(ROLE_ENUM)},当前 {role}")
            continue
        o = old.get((k, col), {})
        changed = role != o.get("role") or bool(r.get("is_join_key")) != bool(o.get("is_join_key"))
        rows.append({"file_key": k, "column": col, "role": role,
                     "is_join_key": bool(r.get("is_join_key")) and role == "id",
                     "suspect": o.get("suspect", False), "basis": o.get("basis", "用户指定"),
                     "source": "user_modified" if changed or r.get("source") == "user_modified"
                               else o.get("source", "inferred")})
    y_roles = [r for r in rows if r["file_key"] == y_key]
    for role in ("target", "month"):
        n = sum(r["role"] == role for r in y_roles)
        if n != 1:
            problems.append(f"data_Y 中 {role} 须恰好 1 列,当前 {n}")
    jk = {r["column"] for r in rows if r["is_join_key"]}
    if not jk:
        problems.append("is_join_key=true 的关联键须 ≥1")
    y_names = {r["column"] for r in y_roles}
    x_names = {r["column"] for r in rows if r["file_key"] != y_key}
    for c in sorted(jk):
        if c not in y_names or c not in x_names:
            problems.append(f"关联键 {c} 须 X/Y 两侧同名存在")
    problems += [f"{r['column']}:feature 仅 data_X 适用" for r in y_roles if r["role"] == "feature"]
    if problems:
        raise ValueError(";".join(problems))
    dd = cfg["data"]
    dd["id_cols"] = sorted({r["column"] for r in rows if r["role"] == "id"})
    dd["join_keys"] = sorted(jk)
    dd["target_col"] = next(r["column"] for r in y_roles if r["role"] == "target")
    dd["month_col"] = next(r["column"] for r in y_roles if r["role"] == "month")
    dd["date_cols"] = sorted({r["column"] for r in rows if r["role"] == "date"})
    dd["exclude_cols"] = sorted({r["column"] for r in rows if r["role"] == "exclude"})
    dd["feature_cols"] = None  # null=剩余全量
    _save_cfg(run_id, cfg)
    env["results"].update({"phase": "confirmed", "column_roles": rows, "user_confirmed": True})
    summary = dict(env.get("summary") or {}, n_confirmed=len(rows),
                   n_user_modified=sum(r["source"] == "user_modified" for r in rows))
    write_artifact(run_id, STEP, TOOL_NAME, env["params"], "success",
                   results=env["results"], summary=summary)
    return env
