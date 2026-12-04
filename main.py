# -*- coding: utf-8 -*-
# main.py — 风控建模 AGENT 入口
# 用法:python main.py --check           框架装配自检(不调 LLM)
#       python main.py                  交互模式(需环境变量 DEEPSEEK_API_KEY),起新 run
#       python main.py --resume <run_id> 续跑已有 run(不生成新 run_id,复用状态机定位)
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# CLI 子进程 sys.path[0]=tools/;主进程导入 tools.common.io_utils(内部 from common.artifact)同样需要 tools/ 在搜索路径
sys.path.insert(0, str(ROOT / "tools"))

from qwen_agent.tools.base import TOOL_REGISTRY

from agents.main_agent import build_main_agent, FUNCTION_LIST
from agents.scheduler import WORKFLOW, advance
from tools.common.io_utils import new_run_id

# ============== LLM 配置 ===============

LLM_config = {  # LLM 连接配置:模型名/服务地址/API Key,供主 Agent 装配使用
    "model_type": "oai_toolfix",                         # 自定义 LLM 类型:修正工具结果消息 tool_call_id 字段
    "model": "deepseek-flash",                           # 模型名,如 qwen-max
    "model_server": "https://api.deepseek.com",          # 兼容 OpenAI 协议的服务地址
    "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),   # API Key,读 Mac 环境变量,禁止明文写入代码
    "generate_cfg": {"use_raw_api": True},               # 走 OpenAI 原生 tools 协议,避免 DeepSeek DSML 文本模板不被识别
}

#============== 框架自检 ===============

def check():
    """验证:五个工具 Agent 已注册、14 个工具脚本存在、状态机 18 步完整"""
    missing = [n for n in FUNCTION_LIST if n not in TOOL_REGISTRY]  # 应注册但未注册的工具 Agent 名单
    assert not missing, f"未注册的工具 Agent:{missing}"
    scripts = [  # 应存在的 14 个工具脚本路径清单
        "tools/csv_peek.py", "tools/data_clean.py", "tools/data_join.py", "tools/missing_single.py",
        "tools/iv_calc.py", "tools/psi_calc.py", "tools/stat_merge.py", "tools/fst_var_select.py",
        "tools/correlation.py", "tools/lgbm_importance.py", "tools/final_var_select.py",
        "tools/bayes_search.py", "tools/model_train.py", "tools/model_save.py",
    ]
    absent = [s for s in scripts if not (ROOT / s).exists()]  # 实际缺失的工具脚本名单
    assert not absent, f"缺失工具脚本:{absent}"
    assert len(WORKFLOW) == 18, "状态机应为 18 步"
    print(f"框架自检通过:工具 Agent {len(FUNCTION_LIST)} 个已注册,工具脚本 {len(scripts)} 个就位,状态机 {len(WORKFLOW)} 步")
    print("决策点:" + ", ".join(s["step"] for s in WORKFLOW if s["decision"]))

#============== 交互模式 ===============

def chat(resume_run_id=None):
    """交互主循环:用户输入 → scheduler.advance(确定性推进)→ LLM 解读结构化状态。
    起新 run 时复制 default_config.json 为 run 级 config(机制见 AGENT/preprocess_agent.md);
    --resume 续跑复用已有 run_id 与 config,断点由 locate_next 按信封定位。
    额外入参登记:用户输入为 JSON 对象时按 {步骤英文名: {入参}} 并入 step_params,如 {"data_peek": {"input": "data/x.csv"}}"""
    assert LLM_config["model"] and LLM_config["api_key"], "请先设置环境变量 DEEPSEEK_API_KEY(已写入 ~/.zshrc,重开终端生效)"
    bot = build_main_agent(LLM_config)  # 主 Agent 实例(纯对话,不持工具)
    if resume_run_id:
        run_id = resume_run_id
        print(f"续跑 run_id:{run_id}")
    else:
        run_id = new_run_id()  # 本次全流程唯一 ID,artifacts 落库按它归组
        run_cfg = ROOT / "config" / "runs" / f"{run_id}.json"
        run_cfg.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "config" / "default_config.json", run_cfg)  # run 级 config 起 run 时复制
        print(f"本次运行 run_id:{run_id}(run 级 config 已复制:{run_cfg})")
    messages = []  # 对话历史,逐轮累积用户与 AGENT 消息
    step_params = {}  # {步骤英文名: 额外入参},透传给 scheduler.advance
    while True:
        query = input("\n用户> ").strip()  # 本轮用户输入
        if query in ("exit", "quit"):
            break
        try:
            p = json.loads(query)
        except json.JSONDecodeError:
            p = None
        if isinstance(p, dict):
            step_params.update(p)  # JSON 对象输入视为入参登记
        state = advance(run_id, step_params=step_params)  # 确定性推进,返回结构化状态
        messages.append({"role": "user",
                         "content": f"[run_id={run_id}] {query}\n[状态机状态]\n{json.dumps(state, ensure_ascii=False)}"})
        response = []  # 本轮 AGENT 返回的消息列表
        for response in bot.run(messages):
            pass
        messages.extend(response)
        print("\nAGENT>", response[-1]["content"])

#============== 入口 ===============

if __name__ == "__main__":
    parser = argparse.ArgumentParser()  # 命令行参数解析器
    parser.add_argument("--check", action="store_true", help="框架装配自检,不调 LLM")
    parser.add_argument("--resume", metavar="RUN_ID", help="续跑已有 run,不生成新 run_id")
    args = parser.parse_args()  # 解析后的命令行参数
    if args.check:
        check()
        sys.exit(0)
    chat(resume_run_id=args.resume)