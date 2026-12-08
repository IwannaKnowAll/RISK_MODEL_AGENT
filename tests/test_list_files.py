# -*- coding: utf-8 -*-
# tests/test_list_files.py — 文件清单(list_files)通用工具单测(沙箱 tmp_path,不落库)
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.common.list_files import list_files

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "common" / "list_files.py"


@pytest.fixture
def tree(tmp_path):
    """金样本目录:根 2 文件(含隐藏)、一级子目录 2 文件(含隐藏)、二级子目录 1 文件"""
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / ".hidden").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.csv").write_text("x", encoding="utf-8")
    (tmp_path / "sub" / "deep").mkdir()
    (tmp_path / "sub" / "deep" / "c.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub2").mkdir()
    (tmp_path / "sub2" / ".h2").write_text("x", encoding="utf-8")
    return tmp_path


def test_markdown_golden(tree):
    """金样本:表头三列;按(层级,相对路径)排序;含隐藏文件不含目录;层级中文标签"""
    md, n = list_files(str(tree))
    assert n == 5
    lines = md.splitlines()
    assert lines[0] == "| 文件名 | 层级 | 绝对路径 |"
    rows = [l.split("|")[1:4] for l in lines[2:]]
    rows = [[c.strip() for c in r] for r in rows]
    assert [(r[0], r[1]) for r in rows] == [
        (".hidden", "当前目录"), ("a.txt", "当前目录"),
        ("b.csv", "一级子目录"), (".h2", "一级子目录"),
        ("c.txt", "二级子目录")]
    assert rows[0][2] == str(tree / ".hidden")
    assert rows[4][2] == str(tree / "sub" / "deep" / "c.txt")


def test_invalid_path_raises(tree):
    """路径不存在/非目录 → ValueError"""
    with pytest.raises(ValueError):
        list_files(str(tree / "no_such_dir"))
    with pytest.raises(ValueError):
        list_files(str(tree / "a.txt"))


def _cli(tmp_path, input_path):
    return subprocess.run([sys.executable, str(SCRIPT), "--config", "unused.json",
                           "--run-id", "20990101_000000", "--input", str(input_path)],
                          capture_output=True, text=True, cwd=tmp_path)


def test_cli_success_no_envelope(tree):
    """CLI 成功:stdout 单行 JSON results.markdown;成功不落库(artifacts/errors 均不产)"""
    proc = _cli(tree, tree)
    assert proc.returncode == 0
    assert len(proc.stdout.strip().splitlines()) == 1
    status = json.loads(proc.stdout)
    assert status["status"] == "success" and status["out"] is None
    assert status["summary"] == {"files": 5}
    assert "| 文件名 | 层级 | 绝对路径 |" in status["results"]["markdown"]
    assert not (tree / "artifacts").exists() and not (tree / "errors").exists()


def test_cli_error_exit2_no_envelope(tree):
    """CLI 业务失败:退出码 2,status=error 含 error 三要素;失败不落库"""
    proc = _cli(tree, tree / "no_such_dir")
    assert proc.returncode == 2
    status = json.loads(proc.stdout)
    assert status["status"] == "error" and status["results"] == {}
    assert status["error"]["code"] == "invalid_param"
    assert status["error"]["message"] and status["error"]["hint"]
    assert not (tree / "artifacts").exists() and not (tree / "errors").exists()