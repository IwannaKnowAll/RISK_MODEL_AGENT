# -*- coding: utf-8 -*-
# tests/test_final_report.py — L1:最终报告(final_report)真实实现 tools/final_report.py
# fixture 手工预置 model_train_eval/shap_contrib_analysis/hyperparam_choose 三信封(结构照真实产物)
# xlsx 断言只用标准库 zipfile + ElementTree 解包(禁引入 openpyxl 等新依赖);测试只用合成数据(AGENTS.md 8.2)
import builtins
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

import pytest

from conftest import ROOT, RUN
from final_report import SHEETS, final_report

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
LIFT_PCT = ["5pct", "10pct", "20pct"]
XLSX = f"reports/{RUN}_final_report.xlsx"


def _bin_rows():
    """3 箱确定性分箱表(字段与 common.eval_tables.bin_table 一致)"""
    return [{"bin": i + 1, "range": f"[{i * 100},{(i + 1) * 100})", "total": 10, "bad": 5 - i,
             "bad_rate": round((5 - i) / 10, 6), "cum_sample_ratio": round((i + 1) / 3, 6),
             "lift": round((5 - i) / 2.5, 6)} for i in range(3)]


def _dist():
    """确定性分布统计(字段与 common.eval_tables.dist_stats 一致)"""
    return {"q_low": 300.0, "q_high": 600.0, "spread": 300.0, "skew": 0.1,
            "pile_ratio": 0.02, "shape": "正常", "rank": "单调递减"}


def _effect_row(total, bad):
    """效果行 fixture(字段与 common.eval_tables.effect_row 一致)"""
    return {"total": total, "bad": bad, "bad_rate": bad / total, "ks": 0.5, "auc": 0.8,
            "lift_5pct": 3.0, "lift_10pct": 2.5, "lift_20pct": 2.0}


def _results(oot=True):
    """model_train_eval 信封 results:oot=False 时 oot 相关全 null(真实实现的 oot 不可用口径)"""
    metrics = {"importance_features": 2, "n_trees": 10}
    for s, base in (("train", 0.5), ("test", 0.45), ("oot", 0.4)):
        ok = oot or s != "oot"
        metrics[f"{s}_ks"] = base if ok else None
        metrics[f"{s}_auc"] = base + 0.3 if ok else None
        for i, pct in enumerate(LIFT_PCT):
            metrics[f"{s}_lift_{pct}"] = 3.0 - i * 0.5 if ok else None
        metrics[f"{s}_shape"] = "正常" if ok else None
        metrics[f"{s}_rank"] = "单调递减" if ok else None
    metrics["psi_train_test"] = 0.01
    metrics["psi_train_oot"] = 0.02 if oot else None
    metrics["psi_test_oot"] = 0.03 if oot else None
    return {"chosen_params": {"num_leaves": 4, "learning_rate": 0.1, "random_state": 7},
            "features": ["f_signal", "f_noise"],
            "metrics": metrics,
            "model_path": f"models/{RUN}_model.txt",
            "bin_tables": {"train": _bin_rows(), "test": _bin_rows(), "oot": _bin_rows() if oot else None},
            "distribution_stats": {"train": _dist(), "test": _dist(), "oot": _dist() if oot else None},
            "score_psi": 0.015 if oot else None,
            "effect_overall": _effect_row(100, 40) if oot else _effect_row(60, 27),
            "effect_monthly": [{"month": "Total", **_effect_row(200, 90)},
                               {"month": 202511, **_effect_row(100, 45)},
                               {"month": 202512, **_effect_row(100, 45)}],
            "score_psi_monthly": {"adjacent_month": [{"base": 202511, "test": 202512,
                                                      "base_sample": 100, "test_sample": 100, "psi": 0.04}],
                                  "vs_first_month": [{"base": 202511, "test": 202512,
                                                      "base_sample": 100, "test_sample": 100, "psi": 0.04}],
                                  "vs_last_month": [{"base": 202512, "test": 202511,
                                                     "base_sample": 100, "test_sample": 100, "psi": 0.05}]},
            "score_dist_plots": {s: ({"edges": [0.0, 1.0, 2.0], "counts": [3, 4],
                                      "kde_x": [0.0, 1.0, 2.0], "kde_y": [1.0, 2.0, 1.0]}
                                     if oot or s != "oot" else None)
                                 for s in ("total", "train", "test", "oot")},
            "feature_info": [{"rank": 1, "feature": "f_signal", "gain": 120.5, "missing_rate": 0.1,
                              "iv_total": 0.3, "iv_train_test": 0.28, "iv_oot": 0.25,
                              "psi_train_test_vs_oot": 0.02, "iv_decay_rate": 0.1},
                             {"rank": 2, "feature": "f_noise", "gain": 0.0, "missing_rate": 0.0,
                              "iv_total": 0.01, "iv_train_test": 0.01, "iv_oot": None,
                              "psi_train_test_vs_oot": 0.0, "iv_decay_rate": 0.0}]}


def _shap_results():
    """shap_contrib_analysis 信封 results:2 特征×1 trial,trial_id 与 hyperparam_choose 一致;
    drift_table/cross_trial 行序与 feature_info rank 序错开,验证按 feature 对齐而非按位置"""
    drift = [{"feature": "f_noise", "mean_shap_test": -0.0001, "mean_shap_oot": 0.0002,
              "mean_abs_shap_test": 0.005, "mean_abs_shap_oot": 0.006,
              "share_test": 0.2, "share_oot": 0.25, "share_delta": 0.05},
             {"feature": "f_signal", "mean_shap_test": 0.001, "mean_shap_oot": 0.0008,
              "mean_abs_shap_test": 0.02, "mean_abs_shap_oot": 0.018,
              "share_test": 0.8, "share_oot": 0.75, "share_delta": 0.05}]
    return {"shap_top_n": 1, "sort_rules": [{"metric": "oot_ks", "weight": 1.0}],
            "trials": [{"trial_id": 12, "drift_table": drift, "shap_max_drift_ratio": 0.05,
                        "shap_max_drift_feature": "f_noise", "shap_mean_share_delta": 0.05}],
            "cross_trial": [{"feature": "f_noise", "mean_share_delta": 0.06, "max_share_delta": 0.08},
                            {"feature": "f_signal", "mean_share_delta": 0.04, "max_share_delta": 0.06}],
            "llm_advice": {"text": "- 建议一\n- 建议二", "note": "仅参考建议，不构成决策"}}


def _all_envelopes(envelope, oot=True):
    """预置 final_report 全部 3 个上游信封;hyperparam_choose 仅 trial_id 被读取"""
    envelope("model_train_eval", _results(oot))
    envelope("shap_contrib_analysis", _shap_results())
    envelope("hyperparam_choose", {"trial_id": 12})


def _sheet_names(path):
    """标准库解 xl/workbook.xml:按序返回 sheet 名"""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("xl/workbook.xml"))
    return [s.attrib["name"] for s in root.find(NS + "sheets")]


def _chart_count(path):
    with zipfile.ZipFile(path) as z:
        return sum(1 for n in z.namelist() if n.startswith("xl/charts/chart") and n.endswith(".xml"))


def _sheet_rows(path, idx):
    """标准库解第 idx 个 sheet(1 基):返回 {列字母: 单元格文本} 行列表"""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(NS + "t")) for si in root]
        root = ET.fromstring(z.read(f"xl/worksheets/sheet{idx}.xml"))
    rows = []
    for row in root.iter(NS + "row"):
        cells = {}
        for c in row.iter(NS + "c"):
            col = "".join(ch for ch in c.attrib["r"] if ch.isalpha())
            v = c.find(NS + "v")
            text = v.text if v is not None else ""
            if c.attrib.get("t") == "s":
                text = shared[int(text)]
            cells[col] = text
        rows.append(cells)
    return rows


def test_xlsx_sheets_and_charts(sandbox, envelope):
    """xlsx 生成,6 sheet 名与顺序固定;模型稳定性 1 图+分箱排序 1 图+分布统计 5 图(spread+图1全群体叠加+三纯kde折线图)"""
    _all_envelopes(envelope)
    results, _ = final_report({}, RUN)
    path = sandbox / results["xlsx_path"]
    assert path.exists()
    assert _sheet_names(path) == SHEETS == ["参数与特征", "模型效果", "模型稳定性", "分箱排序", "分布统计", "入模变量信息"]
    assert _chart_count(path) == 7


def test_results_summary_schema(sandbox, envelope):
    """results={xlsx_path,sheets,source_artifacts};summary={sheets,xlsx_path}"""
    _all_envelopes(envelope)
    results, summary = final_report({}, RUN)
    assert set(results) == {"xlsx_path", "sheets", "source_artifacts"}
    assert results["xlsx_path"] == XLSX
    assert results["sheets"] == SHEETS
    assert results["source_artifacts"] == [f"artifacts/{RUN}_model_train_eval.json",
                                           f"artifacts/{RUN}_shap_contrib_analysis.json",
                                           f"artifacts/{RUN}_hyperparam_choose.json"]
    assert summary == {"sheets": 6, "xlsx_path": XLSX}


def test_table_contents(sandbox, envelope):
    """参数与特征/模型效果(两模块纯抽取)/模型稳定性(PSI+月度)/入模变量信息 表内容与信封一致"""
    res = _results()
    _all_envelopes(envelope)
    final_report({}, RUN)
    path = sandbox / XLSX
    # 参数与特征:参数/值两列 + 特征清单
    rows = _sheet_rows(path, 1)
    assert rows[0] == {"A": "参数", "B": "值"}
    assert rows[1] == {"A": "num_leaves", "B": "4"}
    assert {"A": "特征清单"} in rows and {"A": "f_signal"} in rows and {"A": "f_noise"} in rows
    # 模型效果:模块1 effect_overall 单行表(A1 表头+行1 数据),模块2 逐月效果
    rows = _sheet_rows(path, 2)
    assert list(rows[0].values()) == list(res["effect_overall"].keys())
    assert rows[1]["A"] == "100" and float(rows[1]["D"]) == 0.5
    i = next(j for j, r in enumerate(rows) if r.get("A") == "逐月效果")
    assert list(rows[i + 1].values()) == list(res["effect_monthly"][0].keys())
    assert [rows[i + 2 + j]["A"] for j in range(3)] == ["Total", "202511", "202512"]
    assert rows[i + 2]["B"] == "200" and rows[i + 3]["B"] == "100"
    # 模型稳定性:PSI 3 行表 + 三月度模块
    rows = _sheet_rows(path, 3)
    assert [r["A"] for r in rows[1:4]] == ["psi_train_test", "psi_train_oot", "psi_test_oot"]
    assert float(rows[1]["B"]) == 0.01
    i = next(j for j, r in enumerate(rows) if r.get("A") == "相邻月份PSI(上一月为base)")
    assert rows[i + 1] == {"A": "base", "B": "test", "C": "base_sample", "D": "test_sample", "E": "psi"}
    assert rows[i + 2] == {"A": "202511", "B": "202512", "C": "100", "D": "100", "E": "0.04"}
    j = next(k for k, r in enumerate(rows) if r.get("A") == "各月相对末月PSI(末月为base)")
    assert rows[j + 2] == {"A": "202512", "B": "202511", "C": "100", "D": "100", "E": "0.05"}
    assert {"A": "各月相对首月PSI(首月为base)"} in rows
    # 入模变量信息:纯表 rank 升序,null 透传;SHAP 9 列按 feature 对齐(fixture 行序错开)
    rows = _sheet_rows(path, 6)
    assert list(rows[0].values()) == ["rank", "feature", "gain", "missing_rate", "iv_total", "iv_train_test",
                                      "iv_oot", "psi_train_test_vs_oot", "iv_decay_rate",
                                      "mean_shap_test", "mean_shap_oot", "mean_abs_shap_test", "mean_abs_shap_oot",
                                      "share_test", "share_oot", "share_delta", "mean_share_delta", "max_share_delta"]
    assert rows[1]["A"] == "1" and rows[1]["B"] == "f_signal" and rows[1]["C"] == "120.5"
    assert rows[2]["B"] == "f_noise" and rows[2]["G"] == "null"
    assert float(rows[1]["J"]) == 0.001 and float(rows[1]["P"]) == 0.05  # f_signal chosen trial drift
    assert float(rows[1]["Q"]) == 0.04 and float(rows[1]["R"]) == 0.06  # f_signal cross(cross_trial 行序 f_noise 在前)
    assert float(rows[2]["J"]) == -0.0001 and float(rows[2]["Q"]) == 0.06
    # llm_advice 文本块:标题带固定标注,text 逐行抄录
    i = next(j for j, r in enumerate(rows) if str(r.get("A", "")).startswith("LLM调整建议"))
    assert rows[i]["A"] == "LLM调整建议(仅参考建议，不构成决策)"
    assert rows[i + 1]["A"] == "- 建议一" and rows[i + 2]["A"] == "- 建议二"
    # 分布统计:图数据块转置 2 行(仅 kde_x/kde_y,首列字段名,数据横排),不再展示直方图边界/计数
    rows = _sheet_rows(path, 5)
    i = next(j for j, r in enumerate(rows) if r.get("A") == "total分布图数据")
    assert rows[i + 1] == {"A": "kde_x", "B": "0", "C": "1", "D": "2"}
    assert rows[i + 2] == {"A": "kde_y", "B": "1", "C": "2", "D": "1"}
    assert {"A": "左边界"} not in rows and {"A": "计数"} not in rows
    # G2 float 4 位显示 + 分数列 1 位显示(0.0) + S2 轴界(fixture bad_rate 0.3-0.5 → 0.2/0.6) + 图1 四色 + 分布图纯 line
    CNS = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    with zipfile.ZipFile(path) as z:
        styles = ET.fromstring(z.read("xl/styles.xml"))
        codes = {nf.attrib["formatCode"] for nf in styles.iter(NS + "numFmt")}
        assert {"0.0", "0.0000"} <= codes
        # 分数列实际套 0.0 格式:numFmtId → cellXfs 索引 → 单元格 s 属性(行号 1 基,布局为固定裁决)
        fid = next(nf.attrib["numFmtId"] for nf in styles.iter(NS + "numFmt")
                   if nf.attrib["formatCode"] == "0.0")
        score_style = {str(i) for i, xf in enumerate(styles.find(NS + "cellXfs"))
                       if xf.attrib.get("numFmtId") == fid}
        cells = {c.attrib["r"]: c for c in ET.fromstring(z.read("xl/worksheets/sheet5.xml")).iter(NS + "c")}
        assert cells["B2"].attrib.get("s") in score_style  # q_low 1 位
        assert cells["E2"].attrib.get("s") not in score_style  # skew 仍 4 位
        assert cells["B24"].attrib.get("s") in score_style  # total 块 kde_x(行 24)1 位
        assert cells["B25"].attrib.get("s") not in score_style  # kde_y 仍 4 位
        for n in z.namelist():
            if not (n.startswith("xl/charts/chart") and n.endswith(".xml")):
                continue
            xml = z.read(n).decode("utf-8")
            if "bad_rate" in xml:
                scaling = ET.fromstring(xml).find(f".//{CNS}valAx/{CNS}scaling")
                assert float(scaling.find(CNS + "min").attrib["val"]) == pytest.approx(0.2, abs=1e-9)
                assert float(scaling.find(CNS + "max").attrib["val"]) == pytest.approx(0.6, abs=1e-9)
            if "total/train/test/oot score分布" in xml:
                assert all(c in xml for c in ("FF0000", "00B050", "0070C0", "FFC000"))
            if "score分布" in xml:  # 图1+图2-4 全部纯 kde 折线,无直方图柱
                assert "barChart" not in xml and "lineChart" in xml


def test_oot_null(sandbox, envelope):
    """oot 全 null:不崩;PSI/分布统计写 "null",分箱排序跳过 oot 群体,分布图跳过 oot 组合图;
    模型效果纯抽取(effect_overall 退化 test 群体 fixture)"""
    _all_envelopes(envelope, oot=False)
    results, summary = final_report({}, RUN)
    assert summary["sheets"] == 6
    path = sandbox / results["xlsx_path"]
    assert _sheet_names(path) == SHEETS
    assert _chart_count(path) == 6  # PSI + bad_rate + spread + 图1(total/train/test) + train/test 两纯kde折线图
    eff = _sheet_rows(path, 2)
    assert eff[1]["A"] == "60"
    psi = _sheet_rows(path, 3)
    assert psi[2]["B"] == "null" and psi[3]["B"] == "null"
    bins = _sheet_rows(path, 4)
    assert "oot" not in [r.get("A") for r in bins[1:]]
    assert [r["A"] for r in bins[1:]].count("train") == 3
    dist = _sheet_rows(path, 5)
    assert dist[3]["A"] == "oot" and all(dist[3][c] == "null" for c in "BCDEFGH")
    assert {"A": "oot分布图数据"} not in dist
    titles = [r["A"] for r in dist if "分布图数据" in str(r.get("A", ""))]
    assert titles == ["total分布图数据", "train分布图数据", "test分布图数据"]  # oot null 跳块,图1 仅含可得群体


def test_shap_null(sandbox, envelope):
    """oot 空集/单类上游 SHAP 置 null(modeling_agent.md 口径):9 列全 "null" 透传,llm_advice 块写 "null",不崩"""
    envelope("model_train_eval", _results(oot=False))
    shap = _shap_results()
    shap["trials"][0]["drift_table"] = None
    shap["cross_trial"] = None
    shap["llm_advice"] = None
    envelope("shap_contrib_analysis", shap)
    envelope("hyperparam_choose", {"trial_id": 12})
    results, _ = final_report({}, RUN)
    rows = _sheet_rows(sandbox / results["xlsx_path"], 6)
    assert all(rows[1][c] == "null" for c in "JKLMNOPQR")
    i = next(j for j, r in enumerate(rows) if r.get("A") == "LLM调整建议")
    assert rows[i + 1]["A"] == "null"


def test_note_after_last_data_row(sandbox, envelope):
    """每 sheet 全部数据之后写 3 列口径表(表头名/含义/备注,1 指标 1 行),末行=该 sheet 最后一个指标"""
    _all_envelopes(envelope)
    final_report({}, RUN)
    path = sandbox / XLSX
    last_key = ["特征清单", "lift_20pct", "psi", "lift", "kde_y", "LLM调整建议"]
    for idx in range(1, 7):
        rows = _sheet_rows(path, idx)
        i = next(j for j, r in enumerate(rows) if r.get("A") == "表头名")
        assert rows[i].get("B") == "含义" and rows[i].get("C") == "备注"
        for r in rows[i + 1:]:
            assert set(r) <= {"A", "B", "C"} and r.get("A")  # 口径表仅 3 列且表头名非空
        assert rows[-1]["A"] == last_key[idx - 1]


def _zip_members(path):
    """解包 xlsx 全部成员字节;剔除 docProps/core.xml(xlsxwriter 内嵌创建时间,跨秒重跑必变)"""
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist() if n != "docProps/core.xml"}


def test_idempotent_rerun(sandbox, envelope):
    """幂等:同输入连续执行两次,results/summary 一致,xlsx 内容成员字节一致(创建时间除外)"""
    _all_envelopes(envelope)
    r1, s1 = final_report({}, RUN)
    before = _zip_members(sandbox / r1["xlsx_path"])
    r2, s2 = final_report({}, RUN)
    assert (r1, s1) == (r2, s2)
    assert _zip_members(sandbox / r2["xlsx_path"]) == before


def _cli(cfg_path, sandbox):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "final_report.py"), "--config", cfg_path, "--run-id", RUN],
        cwd=sandbox, capture_output=True, text=True, timeout=60)


def test_cli_success(sandbox, envelope, cfg):
    """CLI 成功:exit 0,stdout 单行 JSON,信封 step/tool 合法,params=={}(零 config 键)"""
    _all_envelopes(envelope)
    r = _cli(cfg(), sandbox)
    assert r.returncode == 0
    assert len(r.stdout.strip().splitlines()) == 1
    s = json.loads(r.stdout.strip())
    assert s["status"] == "success" and s["out"] == f"artifacts/{RUN}_final_report.json"
    assert s["summary"] == {"sheets": 6, "xlsx_path": XLSX}
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["step"] == "final_report" and env["tool"] == "tools/final_report.py"
    assert env["params"] == {}
    assert env["results"]["xlsx_path"] == XLSX
    assert (sandbox / XLSX).exists()


def test_cli_upstream_missing(sandbox, cfg):
    """上游 model_train_eval 信封缺失:exit 2,失败信封落 errors/"""
    r = _cli(cfg(), sandbox)
    assert r.returncode == 2
    s = json.loads(r.stdout.strip())
    assert s["status"] == "error" and s["out"] == f"errors/{RUN}_final_report.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["error"]["code"] == "business_error" and env["results"] == {}


def test_xlsxwriter_missing(sandbox, envelope, monkeypatch, capsys):
    """缺 xlsxwriter:tool_missing 信封落 errors/,hint 给 pip install xlsxwriter,退出码 3"""
    _all_envelopes(envelope)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "xlsxwriter":
            raise ImportError("No module named 'xlsxwriter'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(SystemExit) as ei:
        final_report({}, RUN)
    assert ei.value.code == 3
    out = capsys.readouterr().out.strip()
    assert len(out.splitlines()) == 1
    s = json.loads(out)
    assert s["status"] == "tool_missing" and s["out"] == f"errors/{RUN}_final_report.json"
    env = json.loads((sandbox / s["out"]).read_text(encoding="utf-8"))
    assert env["status"] == "tool_missing" and env["results"] == {}
    assert env["error"]["code"] == "tool_missing"
    assert "pip install xlsxwriter" in env["error"]["hint"]