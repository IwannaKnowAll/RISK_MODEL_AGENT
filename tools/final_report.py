# -*- coding: utf-8 -*-
# tools/final_report.py — 最终报告(final_report),口径见 AGENT/analysis_agent.md「步骤详细口径」
# 读正式建模评估(model_train_eval)信封,分 sheet 整合评估表与图,产 reports/{run_id}_final_report.xlsx
# 本步零 config 键(param_keys=[]);依赖 xlsxwriter,缺失 → tool_missing 信封(退出码 3,hint 给安装命令)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main, print_status, read_latest, write_artifact

STEP = "final_report"
TOOL = "tools/final_report.py"
SHEETS = ["参数与特征", "模型效果", "PSI", "分箱排序", "分布统计", "score_psi"]
SPLITS = ("train", "test", "oot")
BIN_COLS = ["bin", "range", "total", "bad", "bad_rate", "cum_sample_ratio", "lift"]
DIST_COLS = ["q_low", "q_high", "spread", "skew", "pile_ratio", "shape", "rank"]
PSI_KEYS = ["psi_train_test", "psi_train_oot", "psi_test_oot"]


def _cell(v):
    """null → 字符串 "null",其余原样写入"""
    return "null" if v is None else v


def _table(ws, header, rows):
    """从 A1 写表头 + 数据行,返回数据行数"""
    ws.write_row(0, 0, header)
    for i, row in enumerate(rows, start=1):
        ws.write_row(i, 0, row)
    return len(rows)


def final_report(cfg, run_id):
    """读 model_train_eval 信封,6 sheet 固定顺序整合评估表与图,返回 (results, summary)"""
    try:
        import xlsxwriter
    except ImportError as e:
        # 缺依赖协议(AGENTS.md 6):先落 tool_missing 信封到 errors/,状态行 + 退出码 3
        out = write_artifact(run_id, STEP, TOOL, params={}, status="tool_missing",
                             error={"code": "tool_missing", "message": f"缺少依赖 xlsxwriter:{e}",
                                    "hint": "pip install xlsxwriter 后重跑本步"},
                             out_dir="errors")
        print_status(out, "tool_missing", {})
        sys.exit(3)
    res = read_latest(run_id, "model_train_eval")["results"]
    metrics = res["metrics"]
    xlsx_path = Path("reports") / f"{run_id}_final_report.xlsx"
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(xlsx_path))

    # a. 参数与特征:chosen_params 参数/值两列表 + features 清单
    ws = wb.add_worksheet(SHEETS[0])
    n = _table(ws, ["参数", "值"], [[k, _cell(v)] for k, v in res["chosen_params"].items()])
    ws.write(n + 2, 0, "特征清单")
    for i, f in enumerate(res["features"], start=n + 3):
        ws.write(i, 0, f)

    # b. 模型效果(裁决 2026-12-07):纯表两模块零计算纯抽取,无图
    # 模块1 整体效果=effect_overall 单行表(A1 表头+行1 数据);模块2 逐月效果=effect_monthly
    ws = wb.add_worksheet(SHEETS[1])
    overall = res["effect_overall"]
    _table(ws, list(overall.keys()), [[_cell(v) for v in overall.values()]])
    ws.write(3, 0, "逐月效果")
    monthly = res["effect_monthly"]
    header = list(monthly[0].keys())
    ws.write_row(4, 0, header)
    for i, r in enumerate(monthly, start=5):
        ws.write_row(i, 0, [_cell(r[c]) for c in header])

    # c. PSI:3 行表 + 柱状图
    ws = wb.add_worksheet(SHEETS[2])
    _table(ws, ["指标", "值"], [[k, _cell(metrics.get(k))] for k in PSI_KEYS])
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "PSI", "categories": [SHEETS[2], 1, 0, 3, 0],
                      "values": [SHEETS[2], 1, 1, 3, 1]})
    chart.set_title({"name": "PSI"})
    ws.insert_chart(0, 3, chart)

    # d. 分箱排序:bin_tables 三群体堆叠,oot 为 None 跳过该群体,附 bad_rate 折线图
    ws = wb.add_worksheet(SHEETS[3])
    rows, spans = [], {}
    for s in SPLITS:
        bt = res["bin_tables"].get(s)
        if bt is None:
            continue
        start = len(rows) + 1  # 数据起始行(0 为表头)
        rows.extend([[s] + [_cell(r[c]) for c in BIN_COLS] for r in bt])
        spans[s] = (start, len(rows))
    _table(ws, ["群体"] + BIN_COLS, rows)
    chart = wb.add_chart({"type": "line"})
    for s, (r0, r1) in spans.items():
        chart.add_series({"name": s, "categories": [SHEETS[3], r0, 1, r1, 1],
                          "values": [SHEETS[3], r0, 5, r1, 5]})
    chart.set_title({"name": "bad_rate"})
    ws.insert_chart(0, len(BIN_COLS) + 2, chart)

    # e. 分布统计:distribution_stats 三群体,oot None → 该行数值写 null,附 spread 柱状图
    ws = wb.add_worksheet(SHEETS[4])
    rows = []
    for s in SPLITS:
        d = res["distribution_stats"].get(s)
        rows.append([s] + ([_cell(d[c]) for c in DIST_COLS] if d is not None else ["null"] * len(DIST_COLS)))
    _table(ws, ["群体"] + DIST_COLS, rows)
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "spread", "categories": [SHEETS[4], 1, 0, 3, 0],
                      "values": [SHEETS[4], 1, 3, 3, 3]})
    chart.set_title({"name": "spread"})
    ws.insert_chart(0, len(DIST_COLS) + 2, chart)

    # f. score_psi:单行表,null → "null",无图
    ws = wb.add_worksheet(SHEETS[5])
    _table(ws, ["指标", "值"], [["score_psi", _cell(res["score_psi"])]])

    wb.close()
    results = {"xlsx_path": str(xlsx_path), "sheets": SHEETS,
               "source_artifacts": [f"artifacts/{run_id}_model_train_eval.json"]}
    summary = {"sheets": len(SHEETS), "xlsx_path": str(xlsx_path)}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, final_report, param_keys=[])