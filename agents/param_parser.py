# -*- coding: utf-8 -*-
# agents/param_parser.py — 自然语言入参解析器(文本→标准 JSON 入参,红线 3.1:不做任何数值计算)
# server 非 JSON 输入先过本解析器:intent 四值 params/list_files/release/chat
# 纪律:只抽用户明说值,不猜路径、不填默认;必填值抽不出留缺,由状态机 need_params 门引导补参
import json

from agents.llm_client import call_llm

INTENTS = ("params", "list_files", "release", "chat")

SYSTEM = """你是风控建模 WORKFLOW 的入参解析器。把用户自然语言解析为单行 JSON,只输出 JSON 本身,禁止其他文字、禁止代码块包裹。
输出 schema:{"intent": "<params|list_files|release|chat>", "params": {...}}
intent 判定:
- params:用户为某 WORKFLOW 步骤提供入参(如指定窥探文件、指定标签文件)。params={步骤英文名: {入参键: 值}},步骤英文名与入参键只能取自给定命令模板注册表
- list_files:用户请求查看目录文件清单。params={"input": "<目录路径>"}
- release:用户明确同意执行当前待执行动作(如「好的,执行吧」「可以,开始」「没问题,继续」)。仅提供信息(数据位置、路径、目录、文件说明)不构成同意,禁判 release;「重跑/重新执行/再来一遍」+编号或模糊指代(如「重跑第9步」「随便删几个」)不是对当前步的放行,判 chat 引导用步骤名称澄清。params={}
- chat:其余对话(提问、查进度、闲聊)。params={}
抽取纪律:
- 只抽用户明说的值;禁止猜路径、禁止填默认值、禁止编造
- 模板中 < > 包裹的是占位说明不是值,禁止当作入参抽出
- 指代(「第一个文件」「那个目录」)仅当近期对话或文件清单中有明确所指时才解析,解析不出则留缺该键
- 禁止编号指代步骤(「第N步」「NN」):步骤一律用英文名检索(AGENTS 2.3);用户用编号或模糊指代(「重跑第9步」「随便删几个」)时判 chat 引导澄清,不猜步骤、不判 release
- 必填值抽不出就留缺,WORKFLOW 会引导补参,禁止代填
- data_peek 的 input 须为文件路径:单个路径字符串或文件路径 list(多文件 server 自动拆分,逐轮一文件);用户给目录时判 list_files(params.input=该目录),禁止把目录填进 input
- intent 非 params/list_files 时 params 必须为 {}"""


def parse_query(query, locate, templates, required, history, run_id=None):
    """解析一轮自然语言,返回 {"intent", "params"}。
    locate=状态机定位(locate_next 结果);templates=命令模板注册表;required=必填键表;
    history=近期对话文本列表(含文件清单,供指代解析);run_id 非空则 token 用量记入该 run。
    LLM 输出非 JSON 或 schema 非法 → 抛 ValueError,错误直接呈现,不做兜底"""
    ctx = {"用户原话": query, "状态机定位": locate,
           "命令模板注册表": templates, "必填键表": required, "近期对话": history}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)}]
    text = call_llm(messages, run_id=run_id, category="param_parse").strip()
    if text.startswith("```"):  # 剥离 markdown 代码围栏(LLM 常见输出形态归一化)
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    p = json.loads(text)
    if not isinstance(p, dict) or p.get("intent") not in INTENTS or not isinstance(p.get("params"), dict):
        raise ValueError(f"入参解析器输出非法:{text}")
    return {"intent": p["intent"], "params": p["params"]}