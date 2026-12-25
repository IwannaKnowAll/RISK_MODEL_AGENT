# -*- coding: utf-8 -*-
# agents/scheduler.py — 纯代码状态机(WORKFLOW 确定性推进)
# 信封即状态事实源:runs/{run_id}/artifacts/{run_id}_{step}.json,不新增 run 级状态文件
# LLM 不参与推进;本模块只做「定位→组参→直调→解析」,返回结构化状态交 LLM 解读
import json
import re
from pathlib import Path

from qwen_agent.tools.base import TOOL_REGISTRY

import agents  # noqa: F401 触发五个工具 Agent 注册,供 TOOL_REGISTRY 直调
from tools.common import paths

#============== 状态机步骤表(项目文档【2】2 WORKFLOW 代码镜像,19 步,唯一代码事实源,同源改则同改) ===============

WORKFLOW = [
    {"step": "data_peek",            "agent": "preprocess_agent", "decision": False},
    {"step": "column_role_infer",    "agent": "preprocess_agent", "decision": True},
    {"step": "pre_join_clean",       "agent": "preprocess_agent", "decision": True},
    {"step": "data_join",            "agent": "preprocess_agent", "decision": False},
    {"step": "missing_single_stats", "agent": "stats_agent",      "decision": False},
    {"step": "iv_decay_stats",       "agent": "stats_agent",      "decision": False},
    {"step": "psi_stats",            "agent": "stats_agent",      "decision": False},
    {"step": "stat_wide_merge",      "agent": "stats_agent",      "decision": False},
    {"step": "fst_var_select",          "agent": "screen_agent",     "decision": True},
    {"step": "correlation_cluster",  "agent": "stats_agent",      "decision": False},
    {"step": "pre_model_importance", "agent": "stats_agent",      "decision": False},
    {"step": "stat_wide_complete",   "agent": "stats_agent",      "decision": False},
    {"step": "final_var_select",           "agent": "screen_agent",     "decision": True},
    {"step": "bayes_search",         "agent": "modeling_agent",   "decision": False},
    {"step": "shap_contrib_analysis", "agent": "modeling_agent",  "decision": False},
    {"step": "hyperparam_choose",    "agent": "modeling_agent",   "decision": True},
    {"step": "model_train_eval",     "agent": "modeling_agent",   "decision": False},
    {"step": "model_save",           "agent": "modeling_agent",   "decision": False},
    {"step": "final_report",         "agent": "analysis_agent",   "decision": False},
]

#============== 状态定位 ===============

def _read_envelope(run_id, step):
    """读 runs/{run_id}/artifacts/{run_id}_{step}.json;缺失或非 success 返回 None"""
    path = paths.artifact_path(run_id, f"{run_id}_{step}.json")
    if not path.exists():
        return None
    env = json.loads(path.read_text(encoding="utf-8"))
    return env if env.get("status") == "success" else None


def _step_done(run_id, step):
    """步骤完成判定。特判(AGENTS.md 2.4):规则初筛(fst_var_select)无自身信封,
    统计量宽表合并(stat_wide_merge)信封 results.waterfall 键存在即已完成;
    宽表连接(data_join)信封 results.phase=joined 才算完成(precheck_pending 预检信封不算,防流程误推进)"""
    if step == "fst_var_select":
        env = _read_envelope(run_id, "stat_wide_merge")
        return bool(env and "waterfall" in (env.get("results") or {}))
    if step == "data_join":
        env = _read_envelope(run_id, step)
        return bool(env and (env.get("results") or {}).get("phase") == "joined")
    return _read_envelope(run_id, step) is not None


def locate_next(run_id):
    """按注册表顺序定位下一步:
    - 全部完成 → {"state": "done"}
    - 决策步信封 success 但 results.user_confirmed=false → {"state": "paused", ...}(等用户确认写回)
    - 否则首个无 success 信封的步骤 → {"state": "pending", ...}
    特判:拼表前清洗(pre_join_clean)、规则初筛(fst_var_select)与指标终筛(final_var_select)决策门在执行前——
    前置分析已改异步辅助,不再经调度路由;分析信封缺失 → paused+analysis_pending
    (确认卡立即产出,分析由 server 后台异步执行);分析信封 user_confirmed=false → paused
    等用户确认(清洗逐列确认替换值/初筛定阈值/终筛标记删除);确认后才路由执行 Agent"""
    for s in WORKFLOW:
        step = s["step"]
        if _step_done(run_id, step):
            # 清洗/初筛/终筛确认在执行前(门控在分析信封),完成后不再判暂停
            if s["decision"] and step not in ("pre_join_clean", "fst_var_select", "final_var_select"):
                env = _read_envelope(run_id, step)
                if not (env.get("results") or {}).get("user_confirmed", False):
                    return {"state": "paused", "step": step, "agent": s["agent"],
                            "summary": env.get("summary", {}), "results": env.get("results", {})}
            continue
        if step in ("pre_join_clean", "fst_var_select", "final_var_select"):
            # 前置门:分析信封仅作决策门控,不作任何步骤的数据输入依赖(AGENTS 2.4)
            aenv = _read_envelope(run_id, f"analysis_{step}")
            if aenv is None:
                # 分析信封缺失 → paused+analysis_pending:确认卡立即产出,分析由 server 后台异步执行(非阻塞)
                return {"state": "paused", "step": step, "agent": s["agent"],
                        "analysis_pending": True, "summary": {}, "results": {}}
            if not (aenv.get("results") or {}).get("user_confirmed", False):
                return {"state": "paused", "step": step, "agent": s["agent"],
                        "summary": aenv.get("summary", {}), "results": aenv.get("results", {})}
        return {"state": "pending", "step": step, "agent": s["agent"], "decision": s["decision"]}
    return {"state": "done"}

#============== 确定性推进 ===============

# 放行匹配器(单源,server.py 与 main.py 共用):仅无歧义短放行指令全匹配才免解析器;
# 疑问/否定/带从句话术(如「执行了吗」「继续之前先别执行」)不命中,交解析器判 intent 或停调度门;
# JSON 入参登记以 { 开头,自然不匹配
DISPATCH_RELEASE_RE = re.compile(r"(继续|执行|开始)(执行|运行|吧|啊|呀|下一步)*[。！!]?")

# 调度豁免步骤表(统计 Agent 7 步,单源,AGENT/main_agent.md「全步骤逐停调度纪律」同源改则同改):
# 纯统计量计算无决策语义,跳调度门且同一次 advance 连续执行,遇非豁免待执行步返 await_dispatch;
# 前置分析已改异步辅助,不再经调度路由;分析信封缺失返回 paused+analysis_pending
DISPATCH_EXEMPT_STEPS = {
    "missing_single_stats", "iv_decay_stats", "psi_stats", "stat_wide_merge",
    "correlation_cluster", "pre_model_importance", "stat_wide_complete",
}


def is_dispatch_release(query):
    """判定用户本轮输入是否为显式调度放行(无歧义短指令全匹配,strip 后判定;疑问/否定/从句不命中)"""
    return bool(DISPATCH_RELEASE_RE.fullmatch(query.strip()))


# 入参值合法性单源:空串或 <...> 占位形态视同缺值(server 登记复核与 advance 缺参门共用);
# 非字符串不受本门约束(布尔开关等原样透传)
def bad_param_value(v):
    """判定入参值是否为占位/空串(视同缺键);非字符串返回 False"""
    return isinstance(v, str) and (not v.strip() or bool(re.fullmatch(r"<[^<>]+>", v.strip())))


# 步骤入参类型表(类型校验唯一事实源,与 REQUIRED_PARAMS 同层):
# data_peek input 收单路径 str 或路径列表 list(批量一次执行,元素合法性由登记复核与 Agent 边界校验);
# 其余路径/文件键值必须是 str;未列入的键(布尔开关、data_x 列表等)不受类型门约束
PARAM_TYPES = {
    "data_peek": {"input": (str, list)},
    "column_role_infer": {"data_y": str},
}


def bad_param_type(step, k, v):
    """入参类型非法判定(PARAM_TYPES 单源):非法类型视同缺键。
    登记复核(server._vet_params)/advance 缺参门/工具 Agent 边界三处共用,
    防 list 等混入 subprocess 命令裸抛 TypeError"""
    t = PARAM_TYPES.get(step, {}).get(k)
    return t is not None and not isinstance(v, t)


#============== 步骤命名与入参模板(AGENTS.md 2.4 注册表镜像,同源改则同改) ===============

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
    "analysis_pre_join_clean": "清洗前置分析",  # 不入 WORKFLOW,清洗决策门控分析文件
    "analysis_fst_var_select": "初筛前置分析",  # 不入 WORKFLOW,初筛决策门控分析文件
    "analysis_final_var_select": "终筛前置分析",  # 不入 WORKFLOW,终筛决策门控分析文件
}


def step_label(step):
    """步骤指代统一「中文名(英文名)」(AGENTS 2.2),禁止编号指代"""
    return f"{STEP_CN.get(step, step)}({step})"


# 用户命令模板注册表:仅收需要入参的步骤,键结构与 agents/preprocess_agent.py parameters 同源,改则同改
# <占位符> 由用户填写;其余步骤无入参模板(None)
PARAM_TEMPLATES = {
    "data_peek": {"data_peek": {"input": "<待窥探文件路径或路径列表>"}},
    "column_role_infer": {"column_role_infer": {"data_y": "<标签文件 file_key>"}},
    "data_join": {"data_join": {"precheck": False, "force": False}},
}

# 缺参前置门必填键表(PARAM_TEMPLATES 子集,同源改则同改),经 advance(required_params=...)
# 在推进循环内逐执行步校验:缺键或占位/空串值即停(state=need_params),不直调工具、不落失败信封,
# 只引导补参(AGENT/main_agent.md「缺参引导」);data_join 各键有默认值,不设门
REQUIRED_PARAMS = {
    "data_peek": ["input"],
    "column_role_infer": ["data_y"],
}


def opening_text(run_id):
    """新 run 开场引导文本(单源,server.create_run 注入会话历史、main.py 起 run 打印共用)。
    确定性直回:引导用户提供 WORKFLOW 第一步入参,不经 LLM、不推进流程、不落信封;
    Web 端首选文件勾选卡(起 run 即出卡,勾选 csv 登记);两种命令提交方式各独立围栏块
    (围栏硬规则见 AGENT/main_agent.md【缺参引导】,同源同改)"""
    step = WORKFLOW[0]["step"]
    tmpl = json.dumps(PARAM_TEMPLATES[step], ensure_ascii=False, indent=2)
    return (f"新 run 已启动,run_id:{run_id}。\n"
            f"全流程第一步为 {step_label(step)}。Web 端请在「文件勾选卡」勾选 csv 文件登记"
            "(双击文件夹进入,可切换目录);CLI 端请提供入参 input:待窥探文件的实际路径,"
            "单个路径或路径列表,多文件可一次批量登记。\n"
            "两种命令提交方式(各一块,点块上方复制按钮填入对话框):\n"
            "方式一 自然语言:\n"
            "```text\n窥探 data/x.csv\n```\n"
            "方式二 JSON 命令模板(填入入参后发送,JSON 对象视为入参登记):\n"
            f"```json\n{tmpl}\n```\n"
            "登记后回复「继续」执行。")


def advance(run_id, config=None, step_params=None, on_event=None, required_params=None,
            dispatch_approved=False, rerun_step=None):
    """推进:定位 → 调度门(豁免步跳门)→ 缺参前置门 → 组参 {step, run_id}(+config+透传参数)
    → 同进程直调 FunctionAgent.call → 解析单行 JSON。非豁免步每次调用至多执行一步,成功即停
    (放行本轮已消耗);DISPATCH_EXEMPT_STEPS 统计步跳调度门且同一次调用连续执行,
    遇非豁免待执行步返回 await_dispatch;决策暂停/缺参/非 success 同停。
    step_params:{步骤英文名: {额外入参}},如 {"data_peek": {"input": "data/x.csv"}}
    on_event:可选事件回调(默认 None,CLI 行为不变);直调前发 step_start,解析状态行后发 step_end(携带状态行字段)
    required_params:可选 {步骤英文名: [必填键]}(默认 None,CLI 行为不变);待执行步直调前校验,
    缺键、值为占位/空串(bad_param_value)或类型非法(bad_param_type)即返回 state=need_params(携带 missing_params),
    不直调工具、不落失败信封(AGENT/main_agent.md「缺参引导」)
    dispatch_approved:执行前调度确认门放行标记(全步骤逐停纪律,AGENT/main_agent.md);
    False 时非豁免待执行步一律返回 state=await_dispatch 不直调(前置分析已改异步辅助,
    不再经调度路由);豁免统计步不受此门约束
    rerun_step:可重入步骤英文名(如 data_peek 本轮新登记文件):即使信封已存在也强制定位该步重执行,
    调度门/缺参门照常生效;由调用方(server)在本轮新登记入参时传入"""
    executed = []
    approved = dispatch_approved
    while True:
        # 重入定位:仅首轮生效,指定步骤强制 pending,绕过「信封存在即完成」;其余走 locate_next
        if rerun_step and not executed:
            s = next(x for x in WORKFLOW if x["step"] == rerun_step)
            loc = {"state": "pending", "step": rerun_step, "agent": s["agent"], "decision": s["decision"]}
        else:
            loc = locate_next(run_id)
        if loc["state"] == "done":
            return {"state": "done", "executed": executed}
        if loc["state"] == "paused":
            return {**loc, "executed": executed}
        step = loc["step"]
        exempt = step in DISPATCH_EXEMPT_STEPS
        # 全步骤调度确认门(豁免统计步跳门):非豁免待执行步未放行 → 不直调,返回 await_dispatch 交 LLM 呈现待用户放行
        if not exempt and not approved:
            return {"state": "await_dispatch", "step": step, "agent": loc["agent"],
                    "summary": executed[-1]["summary"] if executed else {}, "executed": executed}
        sp = (step_params or {}).get(step, {})
        missing = [k for k in (required_params or {}).get(step, [])
                   if k not in sp or bad_param_value(sp[k]) or bad_param_type(step, k, sp[k])]
        if missing:
            return {**loc, "state": "need_params", "missing_params": missing, "executed": executed}
        params = {"step": step, "run_id": run_id}
        if config:
            params["config"] = config
        params.update((step_params or {}).get(step, {}))
        agent = TOOL_REGISTRY[loc["agent"]]()
        if on_event:
            on_event({"event": "step_start", "step": step, "agent": loc["agent"]})
        status = json.loads(agent.call(json.dumps(params, ensure_ascii=False)))
        if on_event:
            on_event({"event": "step_end", "step": step, **status})
        # 调度参数展示规范:executed 行补 agent/tool/params/out,供 LLM 如实组装六字段(tool 取自 out 信封)
        out_path = status.get("out")
        tool_name = None
        if out_path and Path(out_path).exists():
            tool_name = json.loads(Path(out_path).read_text(encoding="utf-8")).get("tool")
        executed.append({"step": step, "agent": loc["agent"], "status": status.get("status"),
                         "summary": status.get("summary", {}),
                         "tool": tool_name, "params": params, "out": out_path})
        if status.get("status") != "success":
            # 失败详情在信封(协议 5.3),读 out 路径取 error.hint 供 LLM 解读
            error = None
            if out_path and Path(out_path).exists():
                error = json.loads(Path(out_path).read_text(encoding="utf-8")).get("error")
            return {"state": "stopped", "step": step, "status": status.get("status"),
                    "exit_code": status.get("exit_code"), "summary": status.get("summary", {}),
                    "error": error, "executed": executed}
        if not exempt:
            approved = False  # 放行已消耗;后续豁免统计步仍连续执行,非豁免步经调度门停
        # 循环重定位:豁免步连续执行,非豁免待执行步经调度门返回 await_dispatch