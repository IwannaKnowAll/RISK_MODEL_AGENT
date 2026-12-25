# -*- coding: utf-8 -*-
# tests/test_csv_peek.py — L1 金样本:数据窥探(data_peek)真实实现 tools/csv_peek.py
# 金样本为 tmp_path 合成小 CSV,行数/列宽/内存公式值全部手算;只用合成数据(AGENTS.md 8.2)
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUN
from csv_peek import peek, _human_size
from common.artifact import BusinessError, InvalidDataError, write_artifact

CFG = {"peek_rows": 5}

# 金样本:6 行 × 3 列;样本(前 5 行)串长 2/4/1/3/5,平均 3
# 列宽:a=int64→8,b=float64→8,s=object→8+49+3=60
# 内存:n_rows×(8+Σ列宽) → 6×(8+76)=504
GOLD_CSV = (
    "a,b,s\n"
    "1,1.5,ab\n"
    "2,2.5,abcd\n"
    "3,3.5,a\n"
    "4,4.5,abc\n"
    "5,5.5,abcde\n"
    "6,6.5,longer_than_sample\n"
)


def _write_csv(sandbox, name, content):
    p = sandbox / name
    p.write_text(content, encoding="utf-8")
    return str(p)


def _peek(cfg, run_id, *paths):
    """直调 peek(路径列表)后按 cli_main 同款接线落成功信封,供信封合并逻辑读取"""
    results, summary = peek(cfg, run_id, list(paths))
    write_artifact(run_id, "data_peek", "tools/csv_peek.py", params={"peek_rows": cfg.get("peek_rows", 5)},
                   status="success", results=results, summary=summary)
    return results, summary


def test_golden_sample(sandbox):
    """金样本:行数/列/dtype/预览/体积字节/内存公式手算值逐项断言"""
    path = _write_csv(sandbox, "gold.csv", GOLD_CSV)
    results, summary = _peek(CFG, RUN, path)
    e = results["gold"]
    assert e["columns"] == ["a", "b", "s"]
    # 字符串列 dtype 标签随 pandas 版本:2.x=object,3.x=str(kind 均为 O,走同一宽度公式)
    assert e["dtypes"]["a"] == "int64" and e["dtypes"]["b"] == "float64"
    assert e["dtypes"]["s"] in ("object", "str")
    assert e["n_rows"] == 6
    assert len(e["preview"]) == 5 and e["preview"][0] == {"a": 1, "b": 1.5, "s": "ab"}
    assert e["file_size"]["bytes"] == len(GOLD_CSV.encode("utf-8"))
    assert e["mem_estimate"]["bytes"] == 504
    assert summary["peeked"] == ["gold"] and summary["files"] == 1
    assert summary["n_rows"]["gold"] == 6 and summary["failed"] == []
    # 成功信封落 artifacts/,schema 关键字段齐全
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / f"{RUN}_data_peek.json").read_text(encoding="utf-8"))
    assert env["status"] == "success" and env["step"] == "data_peek"
    assert env["params"] == {"peek_rows": 5} and env["results"]["gold"] == e


def test_bool_and_int_width(sandbox):
    """bool=1、int64=8:4 行 → 内存 4×(8+1+8)=68"""
    path = _write_csv(sandbox, "flag.csv", "flag,v\nTrue,1\nFalse,2\nTrue,3\nFalse,4\n")
    e = _peek(CFG, RUN, path)[0]["flag"]
    assert e["dtypes"]["flag"] == "bool"
    assert e["mem_estimate"]["bytes"] == 68


def test_object_with_nan(sandbox):
    """object 列含缺失:串长按非空样本均值计(1+3)/2=2,3 行 → 3×(8+8+59)=225"""
    path = _write_csv(sandbox, "nan.csv", "v,s\n1,x\n2,\n3,yyy\n")
    e = _peek(CFG, RUN, path)[0]["nan"]
    assert e["n_rows"] == 3
    assert e["mem_estimate"]["bytes"] == 225


def test_single_column(sandbox):
    """单列文件:最窄列即该列,3 行 int64 → 3×(8+8)=48"""
    path = _write_csv(sandbox, "one.csv", "v\n1\n2\n3\n")
    e = _peek(CFG, RUN, path)[0]["one"]
    assert e["columns"] == ["v"] and e["n_rows"] == 3
    assert e["mem_estimate"]["bytes"] == 48


def test_header_only(sandbox):
    """仅表头:0 行,预览空,内存预估 0"""
    path = _write_csv(sandbox, "head.csv", "a,b\n")
    e = _peek(CFG, RUN, path)[0]["head"]
    assert e["n_rows"] == 0 and e["preview"] == []
    assert e["mem_estimate"]["bytes"] == 0


def test_merge_and_overwrite(sandbox):
    """多文件按 file_key 合并进同一信封;同文件重跑覆盖更新"""
    p1 = _write_csv(sandbox, "f1.csv", "v\n1\n2\n")
    p2 = _write_csv(sandbox, "f2.csv", "v\n1\n2\n3\n")
    _peek(CFG, RUN, p1)
    results, summary = _peek(CFG, RUN, p2)
    assert set(results) == {"f1", "f2"} and summary["files"] == 2
    _write_csv(sandbox, "f1.csv", "v\n1\n2\n3\n4\n")
    results, summary = _peek(CFG, RUN, p1)
    assert results["f1"]["n_rows"] == 4 and summary["files"] == 2


def test_empty_file(sandbox):
    """零字节文件 → InvalidDataError(退出码 4 语义)"""
    path = _write_csv(sandbox, "empty.csv", "")
    with pytest.raises(InvalidDataError):
        peek(CFG, RUN, [path])


def test_missing_file(sandbox):
    """文件缺失 → BusinessError(退出码 2 语义)"""
    with pytest.raises(BusinessError):
        peek(CFG, RUN, [str(sandbox / "nope.csv")])


def test_bad_suffix(sandbox):
    """非 CSV 后缀 → InvalidDataError"""
    path = _write_csv(sandbox, "data.txt", "a\n1\n")
    with pytest.raises(InvalidDataError):
        peek(CFG, RUN, [path])


def test_batch_partial_success(sandbox):
    """批量部分成功:合法文件入信封,非法文件逐条记 summary.failed(含 path/message/hint),
    信封仍 success;files 计信封总数"""
    ok = _write_csv(sandbox, "gold.csv", GOLD_CSV)
    bad_suffix = _write_csv(sandbox, "data.txt", "a\n1\n")
    missing = str(sandbox / "nope.csv")
    results, summary = _peek(CFG, RUN, ok, missing, bad_suffix)
    assert set(results) == {"gold"}
    assert summary["peeked"] == ["gold"] and summary["files"] == 1
    assert [f["path"] for f in summary["failed"]] == [missing, bad_suffix]
    assert all(f["message"] and f["hint"] for f in summary["failed"])


def test_batch_all_fail_raises_first(sandbox):
    """整批全失败:抛首个错误(缺失文件 BusinessError),不落成功信封"""
    bad_suffix = _write_csv(sandbox, "data.txt", "a\n1\n")
    with pytest.raises(BusinessError):
        peek(CFG, RUN, [str(sandbox / "nope.csv"), bad_suffix])
    assert not (sandbox / "runs" / RUN / "artifacts" / f"{RUN}_data_peek.json").exists()


def test_empty_input_list(sandbox):
    """空路径列表 → BusinessError"""
    with pytest.raises(BusinessError):
        peek(CFG, RUN, [])


def test_human_size():
    """单位自适应 B/KB/MB/GB,手算断言"""
    assert _human_size(512) == "512 B"
    assert _human_size(2048) == "2.00 KB"
    assert _human_size(5 * 1024 ** 2) == "5.00 MB"
    assert _human_size(3 * 1024 ** 3) == "3.00 GB"


def _cli(sandbox, cfg_path, *input_paths):
    """CLI 直调真实脚本,cwd=沙箱,返回 (退出码, stdout 单行 JSON)"""
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "csv_peek.py"),
         "--config", cfg_path, "--run-id", RUN, "--input", *input_paths],
        cwd=sandbox, capture_output=True, text=True, timeout=30)
    return r.returncode, json.loads(r.stdout.strip())


def test_cli_success(sandbox, cfg):
    """CLI 成功:exit 0,stdout 单行 JSON 含 out/status/summary"""
    path = _write_csv(sandbox, "gold.csv", GOLD_CSV)
    code, s = _cli(sandbox, cfg(), path)
    assert code == 0 and s["status"] == "success"
    assert s["out"] == f"runs/{RUN}/artifacts/{RUN}_data_peek.json"
    assert s["summary"]["n_rows"]["gold"] == 6


def test_cli_batch(sandbox, cfg):
    """CLI 批量:--input 多路径一次执行,信封合并全部文件,summary.peeked 逐文件"""
    p1 = _write_csv(sandbox, "f1.csv", "v\n1\n2\n")
    p2 = _write_csv(sandbox, "f2.csv", "v\n1\n2\n3\n")
    code, s = _cli(sandbox, cfg(), p1, p2)
    assert code == 0 and s["status"] == "success"
    assert s["summary"]["peeked"] == ["f1", "f2"] and s["summary"]["files"] == 2
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert set(env["results"]) == {"f1", "f2"}
    assert env["results"]["f2"]["n_rows"] == 3


def test_cli_error_envelopes(sandbox, cfg):
    """CLI 失败:缺文件 exit 2、坏后缀 exit 4,失败信封落 errors/ 且含 error.hint"""
    code, s = _cli(sandbox, cfg(), str(sandbox / "nope.csv"))
    assert code == 2 and s["status"] == "error"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert Path(s["out"]).parts[:3] == ("runs", RUN, "errors") and env["error"]["hint"]
    path = _write_csv(sandbox, "data.txt", "a\n1\n")
    code, s = _cli(sandbox, cfg(), path)
    assert code == 4 and s["status"] == "invalid_data"
    assert Path(s["out"]).parts[:3] == ("runs", RUN, "errors")


def test_write_artifact_keeps_user_confirmed(sandbox):
    """异步分析写回防覆盖:旧分析信封已确认,新 success 写回不带该键 → 保留 user_confirmed=True"""
    name = f"{RUN}_analysis_fst_var_select.json"
    write_artifact(RUN, "fst_var_select", "tests/manual", params={}, status="success",
                   results={"user_confirmed": True}, name=name)
    write_artifact(RUN, "fst_var_select", "tests/manual", params={}, status="success",
                   results={"sensitivity": []}, name=name)
    env = json.loads((sandbox / "runs" / RUN / "artifacts" / name).read_text(encoding="utf-8"))
    assert env["results"]["user_confirmed"] is True
    assert env["results"]["sensitivity"] == []
