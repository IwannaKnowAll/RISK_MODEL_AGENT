# -*- coding: utf-8 -*-
# tools/common/list_files.py — 文件清单(list_files),通用工具,所有 Agent 可语义调用(AGENTS.md 2.5)
# 辅助步骤:不入 WORKFLOW、不作任何步骤上游依赖;不落库(成功/失败均不产信封),仅输出文字
# 输入:--input 目录路径;递归全部子目录,输出三列 Markdown 表(文件名/层级/绝对路径)
# stdout 单行 JSON(协议 4.3):results.markdown 供 Agent 渲染;--config/--run-id 仅为协议兼容,本工具不使用
import argparse
import json
import sys
from pathlib import Path

# 层级中文名:0=当前目录,1~10=一~十级子目录,更深用数字
_CN = "一二三四五六七八九十"


def _level(depth):
    if depth == 0:
        return "当前目录"
    if depth <= 10:
        return f"{_CN[depth - 1]}级子目录"
    return f"{depth}级子目录"


def list_files(input_path):
    """递归列出目录下全部文件(含隐藏文件,不含目录本身),按(层级,相对路径)排序。
    返回 (results, summary);路径不存在/非目录 → ValueError"""
    root = Path(input_path)
    if not root.exists():
        raise ValueError(f"路径不存在: {root}")
    if not root.is_dir():
        raise ValueError(f"输入须为目录,当前是文件: {root}")
    files = [p for p in root.rglob("*") if p.is_file()]
    files.sort(key=lambda p: (len(p.relative_to(root).parts), str(p.relative_to(root))))
    lines = ["| 文件名 | 层级 | 绝对路径 |", "|---|---|---|"]
    max_depth = 0
    for p in files:
        depth = len(p.relative_to(root).parts) - 1
        max_depth = max(max_depth, depth)
        name = p.name.replace("|", "\\|")
        lines.append(f"| {name} | {_level(depth)} | {p.resolve()} |")
    results = {"markdown": "\n".join(lines)}
    summary = {"n_files": len(files), "max_depth": max_depth}
    return results, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--input", required=True)
    args = parser.parse_args()
    try:
        results, summary = list_files(args.input)
    except ValueError as e:
        print(json.dumps({"out": None, "status": "error", "summary": {},
                          "error": {"code": 2, "message": str(e),
                                    "hint": "确认传入路径为存在的目录后重跑文件清单(list_files)"}},
                         ensure_ascii=False))
        sys.exit(2)
    print(json.dumps({"out": None, "status": "success", "summary": summary, "results": results},
                     ensure_ascii=False))
    sys.exit(0)