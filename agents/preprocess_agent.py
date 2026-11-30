# -*- coding: utf-8 -*-
# agents/preprocess_agent.py — 预处理 Agent(阶段一 数据接入,职责见 AGENT/preprocess_agent.md)
# 以 function 形式注册供主 Agent 调用;column_role_infer 单卡双通路在本文件实现(无计算,LLM 仅语义归属)
import csv
import json
from collections import Counter
from pathlib import Path

from qwen_agent.tools.base import BaseTool, register_tool

from agents.tool_runner import run_tool, run_config_path, run_list_files
from tools.common.artifact import BusinessError, read_latest, write_artifact

ROLE_ENUM = ["test_id", "id_number", "mobile", "ds", "target", "month", "feature", "exclude"]  # 8 值封闭枚举
LLM_ENUM = [r for r in ROLE_ENUM if r != "exclude"]  # exclude 禁止 LLM 推断,仅用户下拉选择
JOIN_KEY_ENUM = ["not_key", "x_join_x", "y_join_x", "x_join_x+y_join_x"]  # 连接键枚举组合
KEY_ROLES = ("test_id", "id_number", "mobile", "ds")  # 可标连接键的角色;新列名锁定为角色值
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


def _peek_columns(peek_results, file_key):
    """文件原始列清单:[(原始列名, dtype, 首行样本值)]"""
    r = peek_results[file_key]
    sample = (r.get("preview") or [{}])[0]
    return [(c["name"], c["dtype"], sample.get(c["name"])) for c in r["columns"]]


def _default_new_name(orig, role):
    """身份/日期角色新列名锁定为角色值;其他角色默认原始列名"""
    return role if role in KEY_ROLES else orig


def _history_ref(run_id):
    """跨 run 历史确认记录:扫 artifacts/*_column_role_infer.json(排除当前 run),
    取 user_confirmed=true,run_id 倒序,建原始列名→{role,new_name} 参考表(仅取新 8 值行)"""
    ref = {}
    suffix = f"_{STEP}.json"
    for p in sorted(Path("artifacts").glob(f"*{suffix}"), reverse=True):
        rid = p.name[:-len(suffix)]
        if rid == run_id:
            continue
        try:
            env = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if env.get("status") != "success" or not env.get("results", {}).get("user_confirmed"):
            continue
        for r in env["results"].get("column_roles", []):
            if r.get("role") in ROLE_ENUM and r.get("column") not in ref:
                ref[r["column"]] = {"role": r["role"], "new_name": r.get("new_name", r["column"])}
    return ref


def _status_line(out, status, summary, exit_code, error=None):
    """单行 JSON 状态,与 run_tool 返回同口径(供主 Agent 与前端 maybeConfirm 解析);
    失败时附 error:{code,message,hint},主 Agent 无需另读信封即可定位错因"""
    line = {"out": out, "status": status, "summary": summary, "exit_code": exit_code}
    if error:
        line["error"] = error
    return json.dumps(line, ensure_ascii=False)

#============== function 注册 ===============

@register_tool("preprocess_agent")
class PreprocessAgent(BaseTool):
    description = "预处理 Agent:阶段一数据接入。step=list_files 文件清单(必传 input=目录实际路径,递归列出全部文件,返回 Markdown 表:文件名/层级/绝对路径;不落库,将 results.markdown 渲染给用户;辅助步骤,不入 WORKFLOW);step=data_peek 数据窥探(必传 input=文件实际路径,一次一文件,多文件分别调用);step=column_role_infer 列角色推断(单一决策卡:角色+连接键+新列名合并一张卡;首调必传 data_y=标签文件 file_key,可选 data_x=指标文件 file_key 列表,默认 peek 其余文件,按 peek 回写 config;mode=infer 内部 LLM 推断(默认)/mode=manual 用户人工指定空表;均需用户确认,返回 pending 信封后停止调度等确认卡,禁止自行填写角色/连接键/新列名或抢跑下游);step=pre_join_clean 拼表前清洗(特殊值转nan/日期格式化,不落artifact);step=data_join 宽表连接(默认先快速预检各 data_X 间 X join X 键两两匹配率,任一<100% 停止调度呈现匹配率等用户裁决;用户对话明确继续后传 force=true 跳过预检直接正式连接)"
    parameters = {
        "type": "object",
        "properties": {
            "step": {"type": "string", "enum": ["list_files", "data_peek", "column_role_infer", "pre_join_clean", "data_join"], "description": "执行步骤"},
            "run_id": {"type": "string", "description": "本次运行 ID,格式 YYYYMMDD_HHMMSS"},
            "config": {"type": "string", "description": "配置文件路径,默认 run 级 config/runs/{run_id}.json"},
            "input": {"type": "string", "description": "data_peek:待窥探文件实际路径(CSV/Parquet),一次一文件;list_files:待列出文件的目录实际路径;均由用户在对话中提供"},
            "mode": {"type": "string", "enum": ["infer", "manual"], "description": "column_role_infer 专用:infer=通路1 内部 LLM 语义推断(默认);manual=通路2 用户人工指定(用户明确「我自己填」时传)"},
            "data_y": {"type": "string", "description": "column_role_infer 首调必传:标签文件 file_key(文件名去扩展名,须已 data_peek);按 peek 信封路径回写 config data.data_y"},
            "data_x": {"type": "array", "items": {"type": "string"}, "description": "column_role_infer 可选:指标文件 file_key 列表,默认 peek 信封除 data_y 外其余文件;按 peek 信封路径回写 config data.data_x"},
            "force": {"type": "boolean", "description": "data_join 专用:true=跳过快速预检直接正式连接(仅当预检异常后用户在对话中明确继续时传)"},
        },
        "required": ["step", "run_id"],
    }

    def call(self, params, **kwargs):
        p = json.loads(params) if isinstance(params, str) else params
        step, run_id = p["step"], p["run_id"]
        cfg = p.get("config")
        if step == "list_files":
            return run_list_files(p)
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
            if p.get("force"):
                return run_tool("tools/data_join.py", run_id, cfg)
            line = run_tool("tools/data_join.py", run_id, cfg, flags=["--precheck"])
            j = json.loads(line)
            if j.get("status") != "success":
                return line
            env = json.loads(Path(j["out"]).read_text(encoding="utf-8"))
            if env["results"].get("phase") == "precheck_pending":
                return line  # 预检异常:停止调度,主 Agent 呈现两两匹配率等用户裁决
            return run_tool("tools/data_join.py", run_id, cfg)
        raise ValueError(f"未知步骤:{step}")

#============== 列角色推断:单卡产表 ===============

    def column_role_infer(self, p):
        """单一决策点产表(无计算):登记输入后产角色推断表
        (mode=infer LLM 语义推断 / mode=manual 空表,角色+连接键+新列名同卡)。
        确认写 config 由模块级 confirm_roles 承接(server 结构化分流调用)"""
        run_id = p["run_id"]
        mode = p.get("mode", "infer")
        params = {"mode": mode}
        if p.get("data_y"):
            params["data_y"] = p["data_y"]
        if p.get("data_x"):
            params["data_x"] = p["data_x"]
        try:
            x_keys, y_key = self._register_inputs(run_id, p)
            results, summary = self._roles_pending(run_id, mode, x_keys, y_key)
        except Exception as e:
            err = ({"code": e.code, "message": e.message, "hint": e.hint}
                   if isinstance(e, BusinessError)
                   else {"code": 2, "message": str(e), "hint": "检查数据窥探产物与 config 后重跑本步"})
            out = write_artifact(run_id, STEP, TOOL_NAME, params, "error", error=err)
            return _status_line(out, "error", {}, 2, err)
        out = write_artifact(run_id, STEP, TOOL_NAME, params, "success", results=results, summary=summary)
        return _status_line(out, "success", summary, 0)

    def _register_inputs(self, run_id, p):
        """输入登记:首调传 data_y(可选 data_x)按 peek 登记输入路径回写 config;
        未传且 config 未登记 → missing_param 引导;返回 (x_keys, y_key)"""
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
        return x_keys, y_key

    def _roles_pending(self, run_id, mode, x_keys, y_key):
        """基于原始列名双通路产角色表(角色+连接键+新列名同卡,连接键默认 not_key 由用户标记)"""
        cfg = _load_cfg(run_id)
        peek = read_latest(run_id, "data_peek")["results"]
        files = {k: _peek_columns(peek, k) for k in x_keys + [y_key]}
        if mode == "manual":
            rows = [{"file_key": k, "column": orig, "role": None, "join_key": "not_key",
                     "new_name": orig, "suspect": False, "basis": "待用户指定", "source": "inferred"}
                    for k, cols in files.items() for (orig, _, _) in cols]
            naming_rules = []
        else:
            rows, naming_rules = self._infer_roles(cfg, files, y_key, self._load_dict(cfg),
                                                   _history_ref(run_id))
        rows.sort(key=lambda r: not r["suspect"])  # 疑似无关列置顶(稳定排序保留文件序)
        results = {"phase": "roles_pending", "column_roles": rows,
                   "naming_rules": naming_rules, "user_confirmed": False}
        summary = {"n_columns": len(rows), "n_suspect": sum(r["suspect"] for r in rows), "mode": mode}
        return results, summary

    def _load_dict(self, cfg):
        """读指标字典 {指标名:中文含义};字典可选:dict_name_col/dict_desc_col 未配置 → 空字典,
        data_X 列不作疑似无关标记。配置了列名则 dict_file 必须存在且含该两列"""
        d = cfg["data"]
        if not d.get("dict_name_col") or not d.get("dict_desc_col"):
            return {}
        p = Path(d["dict_file"])
        if not p.exists():
            raise BusinessError(f"指标字典不存在:{p}",
                                "确认 config data.dict_file 路径;或清空 dict_name_col/dict_desc_col 跳过字典",
                                code="missing_param")
        name_col, desc_col = d["dict_name_col"], d["dict_desc_col"]
        with open(p, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            missing = [c for c in (name_col, desc_col) if c not in (reader.fieldnames or [])]
            if missing:
                raise BusinessError(f"指标字典缺少列:{missing}",
                                    f"确认 dict_name_col/dict_desc_col;字典实际列:{reader.fieldnames}",
                                    code="invalid_param")
            return {r[name_col]: r[desc_col] for r in reader}

    def _infer_roles(self, cfg, files, y_key, dict_map, hist):
        """通路1:内部 LLM 总结列名规则 + 逐列语义归属(基于原始列名,参考跨 run 历史确认记录),
        代码确定性覆盖(规范名/config target_col/month_col/字典成员);LLM 禁止输出 exclude,
        判不出兜底:data_X → feature,data_Y → target"""
        from qwen_agent.llm import get_chat_model
        from main import LLM_config  # 函数内懒 import,防循环依赖
        if not LLM_config.get("api_key"):
            raise BusinessError("缺少环境变量 DEEPSEEK_API_KEY",
                                "设置后重跑;或 mode=manual 走人工指定通路", code="missing_param")
        dd = cfg["data"]
        lines = []
        for k, cols in files.items():
            side = "data_Y" if k == y_key else "data_X"
            for orig, dtype, sample in cols:
                desc = dict_map.get(orig)
                h = hist.get(orig)
                lines.append(f"{k}({side}) | 列名={orig} | dtype={dtype} | 样本={sample!r} | "
                             + (f"字典含义={desc}" if desc else ("无字典" if not dict_map else "字典缺失"))
                             + (f" | 历史确认={h['role']}(新列名 {h['new_name']})" if h else ""))
        prompt = (
            "你是金融信贷风控数据管家。下面是各输入文件的列清单(原始列名/类型/首行样本/指标字典含义/跨 run 历史确认记录)。\n"
            "任务:1) 总结列名命名规则(前缀类/包含类/语义类);2) 将每列归属到封闭枚举 "
            "role∈{test_id,id_number,ds,mobile,target,month,feature},每列附一句话依据 basis。\n"
            "语义:test_id=索引/客户号类字段,id_number=身份证,mobile=手机号,ds=日期,target=标签,month=月份,feature=指标。\n"
            "约束:禁止输出 exclude(无关仅由用户选择);target/month 仅 data_Y;feature 仅 data_X;"
            "data_X 判不出的列一律 feature,data_Y 判不出的列一律 target;"
            "历史确认记录为往期 run 用户确认结果,作强参考;config 参考(仅参考不强制):"
            f"id_cols={dd.get('id_cols')},x_join_x_keys={dd.get('x_join_x_keys')},"
            f"y_join_x_keys={dd.get('y_join_x_keys')},target_col={dd.get('target_col')},month_col={dd.get('month_col')}。"
            "禁止任何数值计算,只凭列名语义/样本形态/字典含义/历史记录判断。\n"
            "契约:column 必须逐字复制清单中的原始列名(禁止改写/规范化/翻译);role 必须逐字使用枚举英文值(禁止中文/旧枚举);"
            "清单每列都必须输出归属,不得遗漏;判不出角色的列必须显式填 feature(data_X)/target(data_Y)。\n"
            '只输出 JSON:{"naming_rules":["..."],"columns":[{"file_key":"...","column":"...","role":"...","basis":"..."}]}\n'
            "列清单:\n" + "\n".join(lines))
        expected = {(k, orig) for k, cols in files.items() for orig, _, _ in cols}
        for attempt in range(2):
            resp = None
            for chunk in get_chat_model(LLM_config).chat(messages=[{"role": "user", "content": prompt}]):
                resp = chunk  # use_raw_api 仅支持全量流式,取末帧完整响应
            text = resp[-1]["content"]
            if isinstance(text, list):
                text = "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in text)
            parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
            llm_rows = {(r["file_key"], r["column"]): r for r in parsed.get("columns", [])}
            # 覆盖校验:缺列=契约违反(改名/漏列/空表),纠正重试一次;仍缺 → 报错落库,不静默全量兜底
            missing = sorted(expected - set(llm_rows))
            if not missing:
                break
            if attempt == 0:
                prompt += ("\n纠正:上次响应遗漏或改写了列名。本次必须逐字输出以下每列的归属,column 逐字等于原始列名: "
                           + ", ".join(f"{k}.{c}" for k, c in missing))
            else:
                raise BusinessError(f"LLM 角色归属缺列(重试后仍缺): {missing[:10]}",
                                    "重跑 column_role_infer;或 mode=manual 走人工指定通路",
                                    code="llm_coverage")
        rows = []
        for k, cols in files.items():
            is_y = k == y_key
            for orig, dtype, sample in cols:
                lr = llm_rows.get((k, orig), {})
                role, basis = lr.get("role"), lr.get("basis", "LLM 语义归属")
                in_dict = orig in dict_map
                # 确定性覆盖:规范名 > config target_col/month_col > 字典成员 > LLM 语义
                if orig in KEY_ROLES:
                    role, basis = orig, f"规范名 {orig}"
                elif orig == "month":
                    role, basis = ("month", "规范名 month(月份列)") if is_y else ("feature", "data_X 月份类列兜底指标")
                elif is_y and orig == dd.get("target_col"):
                    role, basis = "target", "命中 config target_col"
                elif is_y and orig == dd.get("month_col"):
                    role, basis = "month", "命中 config month_col"
                elif not is_y and in_dict:
                    role, basis = "feature", f"指标字典存在:{dict_map[orig]}"
                elif role not in LLM_ENUM:
                    role, basis = (("target", "判不出角色,兜底标签") if is_y
                                   else ("feature", "判不出角色,兜底指标"))
                elif not is_y and role in ("target", "month"):
                    role, basis = "feature", "target/month 仅 data_Y 适用,兜底指标"
                elif is_y and role == "feature":
                    role, basis = "target", "feature 仅 data_X 适用,兜底标签"
                suspect = (not is_y) and role == "feature" and not in_dict and bool(dict_map)
                rows.append({"file_key": k, "column": orig, "role": role, "join_key": "not_key",
                             "new_name": _default_new_name(orig, role),
                             "suspect": suspect, "basis": basis, "source": "inferred"})
        return rows, parsed.get("naming_rules", [])

#============== 确认写回(server [CONFIRM] 结构化分流调用,校验失败抛 ValueError → HTTP 400) ===============

def confirm_roles(run_id, decisions):
    """单卡确认:校验角色/连接键/新列名 → 由 new_name≠原始列名行生成 column_mapping →
    写 run 级 config 落点 → 信封 phase=confirmed;改标行 source=user_modified,basis/suspect 沿用推断信封"""
    rows_in = decisions.get("column_roles")
    if not isinstance(rows_in, list) or not rows_in:
        raise ValueError("decisions.column_roles 须为非空列表")
    env = read_latest(run_id, STEP)
    peek = read_latest(run_id, "data_peek")["results"]
    cfg = _load_cfg(run_id)
    x_keys, y_key = _data_files(cfg)
    expected = {(k, c["name"]) for k in x_keys + [y_key] for c in peek[k]["columns"]}
    got = {(r.get("file_key"), r.get("column")) for r in rows_in}
    if got != expected:
        raise ValueError(f"角色表须覆盖全部列且不新增:缺 {sorted(expected - got)},多 {sorted(got - expected)}")
    old = {(r["file_key"], r["column"]): r for r in env["results"].get("column_roles", [])}
    rows, problems = [], []
    for r in rows_in:
        k, col, role = r.get("file_key"), r.get("column"), r.get("role")
        jk = r.get("join_key", "not_key")
        if role not in ROLE_ENUM:
            problems.append(f"{k}.{col}:role 须为 {'/'.join(ROLE_ENUM)},当前 {role}")
            continue
        if jk not in JOIN_KEY_ENUM:
            problems.append(f"{k}.{col}:join_key 须为 {'/'.join(JOIN_KEY_ENUM)},当前 {jk}")
            continue
        if role not in KEY_ROLES and jk != "not_key":
            problems.append(f"{k}.{col}:角色 {role} 禁止作连接键(仅 {'/'.join(KEY_ROLES)} 可标)")
            jk = "not_key"
        new = r.get("new_name") or col
        if not isinstance(new, str) or not new.strip():
            problems.append(f"{k}.{col}:new_name 须为非空字符串")
            continue
        if role in KEY_ROLES and new != role:
            problems.append(f"{k}.{col}:角色 {role} 的新列名固定为 {role},不可自定义")
            new = role
        o = old.get((k, col), {})
        changed = (role != o.get("role") or jk != o.get("join_key", "not_key")
                   or new != o.get("new_name", col))
        rows.append({"file_key": k, "column": col, "role": role, "join_key": jk, "new_name": new,
                     "suspect": o.get("suspect", False), "basis": o.get("basis", "用户指定"),
                     "source": "user_modified" if changed or r.get("source") == "user_modified"
                               else o.get("source", "inferred")})
    by_file = {k: [r for r in rows if r["file_key"] == k] for k in x_keys + [y_key]}
    for k, rs in by_file.items():
        if not any(r["role"] in KEY_ROLES for r in rs):
            problems.append(f"{k}:索引(test_id)/身份证(id_number)/手机号(mobile)/日期(ds)至少其一,当前四者皆缺")
        dup = sorted(n for n, c in Counter(r["new_name"] for r in rs).items() if c > 1)
        if dup:
            problems.append(f"{k}:映射后列名重复 {dup}")
    y_roles = by_file[y_key]
    n_target = sum(r["role"] == "target" for r in y_roles)
    if n_target != 1:
        problems.append(f"data_Y 中 target 须恰好 1 列,当前 {n_target}")
    n_month = sum(r["role"] == "month" for r in y_roles)
    if n_month > 1:
        problems.append(f"data_Y 中 month 至多 1 列,当前 {n_month}")
    if n_month == 0:
        # month 缺省:拼表前清洗(pre_join_clean)从 Y 唯一日期(ds)列派生 month(%Y%m 整型)
        n_ds = sum(r["role"] == "ds" for r in y_roles)
        if n_ds != 1:
            problems.append(f"data_Y 无 month 列时日期(ds)须恰好 1 列以派生月份,当前 {n_ds};多余日期列请改标 exclude")
        if any(r["new_name"] == "month" for r in y_roles):
            problems.append("data_Y 无 month 列但已有列映射为 month,与派生月份列撞名,请改新列名")
    problems += [f"{r['column']}:feature 仅 data_X 适用" for r in y_roles if r["role"] == "feature"]
    for k in x_keys:
        problems += [f"{k}.{r['column']}:{r['role']} 仅 data_Y 适用"
                     for r in by_file[k] if r["role"] in ("target", "month")]
    # 跨 data_X 同名指标冲突(基于 new_name,冲突后缀由用户在新列名列标注)
    seen = {}
    for k in x_keys:
        for r in by_file[k]:
            if r["role"] != "feature":
                continue
            n = r["new_name"]
            if n in seen and seen[n] != k:
                problems.append(f"跨 data_X 同名指标冲突:{n}({seen[n]} 与 {k}),请在新列名标注后缀")
            seen[n] = k
    # 连接键校验:x_join_x 键须存在于全部 data_X;y_join_x 键 ≥1 且 Y 与 X 两侧同名
    xk = sorted({r["new_name"] for r in rows if "x_join_x" in r["join_key"]})
    yk = sorted({r["new_name"] for r in rows if "y_join_x" in r["join_key"]})
    if not yk:
        problems.append("Y join X 连接键须 ≥1")
    y_names = {r["new_name"] for r in y_roles}
    x_names = {k: {r["new_name"] for r in by_file[k]} for k in x_keys}
    x_union = set().union(*x_names.values())
    for c in yk:
        if c not in y_names or c not in x_union:
            problems.append(f"Y join X 键 {c} 须 Y 与 X 两侧同名存在")
    for c in xk:
        miss = [k for k in x_keys if c not in x_names[k]]
        if miss:
            problems.append(f"X join X 键 {c} 须存在于全部 data_X,缺少:{miss}")
    if problems:
        raise ValueError(";".join(problems))
    dd = cfg["data"]
    dd["column_mapping"] = {}
    for k in x_keys + [y_key]:
        m = {r["column"]: r["new_name"] for r in by_file[k] if r["new_name"] != r["column"]}
        if m:
            dd["column_mapping"][k] = m
    dd["id_cols"] = sorted({r["new_name"] for r in rows if r["role"] in ("test_id", "id_number", "mobile")})
    dd["x_join_x_keys"] = xk
    dd["y_join_x_keys"] = yk
    dd["target_col"] = next(r["new_name"] for r in y_roles if r["role"] == "target")
    month_row = next((r for r in y_roles if r["role"] == "month"), None)
    dd["month_col"] = month_row["new_name"] if month_row else "month"
    dd["month_derive_from"] = None if month_row else "ds"  # 非空=拼表前清洗从该列派生 month(%Y%m 整型)
    dd["ds_cols"] = sorted({r["new_name"] for r in rows if r["role"] == "ds"})
    dd["exclude_cols"] = sorted({r["new_name"] for r in rows if r["role"] == "exclude"})
    dd["feature_cols"] = None  # null=剩余全量
    _save_cfg(run_id, cfg)
    env["results"].update({"phase": "confirmed", "column_roles": rows, "user_confirmed": True})
    summary = dict(env.get("summary") or {}, n_confirmed=len(rows),
                   n_user_modified=sum(r["source"] == "user_modified" for r in rows))
    write_artifact(run_id, STEP, TOOL_NAME, env["params"], "success",
                   results=env["results"], summary=summary)
    return env