# -*- coding: utf-8 -*-
# tools/final_report.py — 最终报告(final_report),口径见 AGENT/analysis_agent.md「步骤详细口径」
# 读正式建模评估(model_train_eval)信封,分 sheet 整合评估表与图,产 reports/{run_id}_final_report.xlsx
# 二轮裁决(2026-12-07):6 sheet=参数与特征/模型效果/模型稳定性/分箱排序/分布统计/入模变量信息;
# 每 sheet 在有数据的最后一行的下一行写口径注释(含图数据块/多模块 sheet 放全部数据之后),表头仍 A1 起
# 本步零 config 键(param_keys=[]);依赖 xlsxwriter,缺失 → tool_missing 信封(退出码 3,hint 给安装命令)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main, print_status, read_latest, write_artifact

STEP = "final_report"
TOOL = "tools/final_report.py"
SHEETS = ["参数与特征", "模型效果", "模型稳定性", "分箱排序", "分布统计", "入模变量信息"]
SPLITS = ("train", "test", "oot")
BIN_COLS = ["bin", "range", "total", "bad", "bad_rate", "cum_sample_ratio", "lift"]
DIST_COLS = ["q_low", "q_high", "spread", "skew", "pile_ratio", "shape", "rank"]
PSI_KEYS = ["psi_train_test", "psi_train_oot", "psi_test_oot"]
MONTHLY_MODULES = [("adjacent_month", "相邻月份PSI(上一月为base)"),
                   ("vs_first_month", "各月相对首月PSI(首月为base)"),
                   ("vs_last_month", "各月相对末月PSI(末月为base)")]
PLOT_COLS = ["左边界", "右边界", "计数", "kde_x", "kde_y"]
INFO_COLS = ["rank", "feature", "gain", "missing_rate", "iv_total", "iv_train_test",
             "iv_oot", "psi_train_test_vs_oot", "iv_decay_rate"]
# 各 sheet 口径注释(写在有数据的最后一行的下一行)
NOTE_PARAMS = ("口径:参数=超参挑选(hyperparam_choose)用户确认的超参数组 chosen_params;"
               "特征清单=指标终筛(final_var_select)保留的入模变量清单。")
NOTE_EFFECT = ("口径:整体效果=test+oot 合并群体(oot 空集退化为 test),逐月效果=全量 train+test+oot 按 month 分组,"
               "Total 行为全量;KS/AUC 在 score 上计算(分数越大坏率越低,传 -score);"
               "lift_Npct=分数最低前 N% 样本坏率/该群体整体坏率,分位点来自 search.lift_points;"
               "单一类别群体 KS/AUC/LIFT 为 null。")
NOTE_STABILITY = ("口径:psi_train_test/psi_train_oot/psi_test_oot 以 train 分数等频 binning.psi_bins 箱边界套两群体逐箱占比比较;"
                  "月度 PSI=全量 train+test+oot score 按 month 分组,相邻月以上一月为 base、首/末月系列以首/末月为 base,"
                  "base 等频 binning.psi_bins 定边界套两群体;PSI=Σ(a-e)ln(a/e),占比 0 取 1e-6;null 表示 oot 空集或单类。")
NOTE_BIN = ("口径:train/test/oot 三群体各自 score 升序等频 binning.eval_bins 箱;"
            "bad_rate=箱内坏样本/箱内样本,cum_sample_ratio=累计样本占比,lift=箱内坏率/该群体整体坏率;"
            "oot 空集或单类时无 oot 行。")
NOTE_DIST = ("口径:分布统计表为三群体分位跨度/偏度/单一整数分最大堆积占比与 shape/rank 标签"
             "(阈值来自 shape_rules,rank 用等频 binning.eval_bins 箱);"
             "分布图数据为等宽 binning.dist_plot_bins 箱直方图+gaussian_kde 趋势线(kde_y 已缩放至计数量纲同轴展示);"
             "oot 空集或单类时无 oot 图,null 表示 oot 空集或单类。")
NOTE_INFO = ("口径:gain=最终模型 best_iteration 的 feature_importance('gain'),rank=gain 降序名次(并列按入模顺序);"
             "missing_rate/iv_total/iv_train_test/iv_oot/psi_train_test_vs_oot/iv_decay_rate 纯抽取统计量宽表"
             "(stat_wide_merge),null 透传,不重复计算。")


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
    ws.write(n + 3 + len(res["features"]), 0, NOTE_PARAMS)

    # b. 模型效果:纯表两模块零计算纯抽取,无图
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
    ws.write(5 + len(monthly), 0, NOTE_EFFECT)

    # c. 模型稳定性:PSI 3 行表 + 柱状图 + 三月度明细表(各 month/psi 两列,带模块标题)
    ws = wb.add_worksheet(SHEETS[2])
    _table(ws, ["指标", "值"], [[k, _cell(metrics.get(k))] for k in PSI_KEYS])
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "PSI", "categories": [SHEETS[2], 1, 0, 3, 0],
                      "values": [SHEETS[2], 1, 1, 3, 1]})
    chart.set_title({"name": "PSI"})
    ws.insert_chart(0, 3, chart)
    r, last = 5, 3
    for key, title in MONTHLY_MODULES:
        ws.write(r, 0, title)
        ws.write_row(r + 1, 0, ["month", "psi"])
        rows = res["score_psi_monthly"][key]
        for i, d in enumerate(rows, start=r + 2):
            ws.write_row(i, 0, [d["month"], _cell(d["psi"])])
        last = r + 1 + len(rows)
        r = last + 2
    ws.write(last + 1, 0, NOTE_STABILITY)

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
    ws.write(len(rows) + 1, 0, NOTE_BIN)

    # e. 分布统计:distribution_stats 三群体表 + spread 柱状图;
    # score_dist_plots 三张直方图+kde 组合图,图数据写表下方单元格,oot null 跳过该图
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
    ws.insert_chart(0, 15, chart)
    r, last = 5, 3
    for s in SPLITS:
        dp = res["score_dist_plots"].get(s)
        if dp is None:
            continue
        ws.write(r, 0, f"{s}分布图数据")
        ws.write_row(r + 1, 0, PLOT_COLS)
        nb = len(dp["counts"])
        for i in range(nb):
            ws.write_row(r + 2 + i, 0, [dp["edges"][i], dp["edges"][i + 1], dp["counts"][i]])
        n_kde = len(dp["kde_x"]) if dp["kde_x"] is not None else 0
        for j in range(n_kde):
            ws.write_row(r + 2 + j, 3, [dp["kde_x"][j], dp["kde_y"][j]])
        hist = wb.add_chart({"type": "column"})
        hist.add_series({"name": f"{s}计数", "categories": [SHEETS[4], r + 2, 0, r + 1 + nb, 0],
                         "values": [SHEETS[4], r + 2, 2, r + 1 + nb, 2]})
        if n_kde:
            line = wb.add_chart({"type": "line"})
            line.add_series({"name": f"{s}kde", "categories": [SHEETS[4], r + 2, 3, r + 1 + n_kde, 3],
                             "values": [SHEETS[4], r + 2, 4, r + 1 + n_kde, 4]})
            hist.combine(line)
        hist.set_title({"name": f"{s} score分布"})
        ws.insert_chart(r, 6, hist)
        last = r + 1 + max(nb, n_kde)
        r = last + 2
    ws.write(last + 1, 0, NOTE_DIST)

    # f. 入模变量信息:feature_info 纯表(rank 升序),无图
    ws = wb.add_worksheet(SHEETS[5])
    info = res["feature_info"]
    _table(ws, INFO_COLS, [[_cell(d[c]) for c in INFO_COLS] for d in info])
    ws.write(len(info) + 1, 0, NOTE_INFO)

    wb.close()
    results = {"xlsx_path": str(xlsx_path), "sheets": SHEETS,
               "source_artifacts": [f"artifacts/{run_id}_model_train_eval.json"]}
    summary = {"sheets": len(SHEETS), "xlsx_path": str(xlsx_path)}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, final_report, param_keys=[])