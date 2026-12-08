# -*- coding: utf-8 -*-
# tools/common/list_files.py — 文件清单(通用工具,AGENTS 2.5;不入 WORKFLOW、不落库、仅文字输出)
# 口径见 AGENT/preprocess_agent.md「文件清单」:递归全部子目录列出所有文件(含隐藏文件,不含目录本身),
# 按(层级,相对路径)排序,三列 Markdown 表(文件名/层级/绝对路径)经 stdout 单行 JSON results.markdown 返回;
# --config/--run-id 仅为协议兼容,本工具不使用
import argparse
import json
import sys
from pathlib import Path

_CN_DIGITS = "零一二三四五六七八九"


def _cn_num(n):
    """1-99 中文数字(层级标签用);超出范围回退阿拉伯数字"""
    if n < 1 or n > 99:
        return str(n)
    tens, ones = divmod(n, 10)
    if tens == 0:
        return _CN_DIGITS[ones]
    if tens == 1:
        return "十" + (_CN_DIGITS[ones] if ones else "")
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")


def _level_label(depth):
    """层级列:当前目录/一级子目录/二级子目录……"""
    return "当前目录" if depth == 0 else f"{_cn_num(depth)}级子目录"


def list_files(dir_path):
    """递归列出目录下全部文件,返回 (Markdown 表文本, 文件数)。
    路径不存在或非目录 → ValueError(业务失败,退出码 2)"""
    root = Path(dir_path)
    if not root.is_dir():
        raise ValueError(f"路径不存在或非目录: {dir_path}")
    entries = []
    for p in root.rglob("*"):
        if p.is_file():
            rel = p.relative_to(root)
            entries.append((len(rel.parts) - 1, rel.as_posix(), p.name, str(p.resolve())))
    entries.sort(key=lambda e: (e[0], e[1]))
    lines = ["| 文件名 | 层级 | 绝对路径 |", "|---|---|---|"]
    for depth, _, name, abs_path in entries:
        lines.append(f"| {name} | {_level_label(depth)} | {abs_path} |")
    return "\n".join(lines), len(entries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--run-id")
    ap.add_argument("--input", required=True)
    args = ap.parse_args()
    try:
        markdown, n = list_files(args.input)
    except ValueError as e:
        print(json.dumps({"out": None, "status": "error", "results": {}, "summary": {},
                          "error": {"code": "invalid_param", "message": str(e),
                                    "hint": "核对目录路径存在且为目录后重试"}}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps({"out": None, "status": "success", "results": {"markdown": markdown},
                      "summary": {"files": n}}, ensure_ascii=False))


if __name__ == "__main__":
    main()