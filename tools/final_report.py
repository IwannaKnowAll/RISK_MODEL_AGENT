# -*- coding: utf-8 -*-
# tools/final_report.py — 最终报告(final_report),口径见 AGENT/analysis_agent.md「步骤详细口径」
# 读正式建模评估(model_train_eval)/SHAP贡献分析(shap_contrib_analysis)/超参挑选(hyperparam_choose)信封,
# 分 sheet 整合评估表与图,产 reports/{run_id}_final_report.xlsx
# 三轮裁决(2026-12-07):6 sheet=参数与特征/模型效果/模型稳定性/分箱排序/分布统计/入模变量信息;
# 每 sheet 全部数据之后写 3 列口径表(表头名/含义/备注,1 指标 1 行),表头仍 A1 起;
# float 单元格显示 4 位小数(值与信封全精度不变);月度 PSI 五列 base/test/base_sample/test_sample/psi;
# bad_rate 折线图轴界±AXIS_PAD;分布统计 4 图(图1 全群体 kde 叠加红绿蓝黄,图2-4 各群体纯 kde 折线),图数据块转置 2 行(kde_x/kde_y);
# 分数列(q_low/q_high/spread/kde_x)显示 1 位小数(SCORE_FMT,值全精度不变)
# 入模变量信息扩 SHAP 9 列(chosen trial drift_table 7 列+cross_trial 2 列,按 feature 对齐纯抄录)+llm_advice 文本块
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
PLOT_ROWS = ["kde_x", "kde_y"]  # 图数据块转置行字段(首列字段名,数据横排;裁决二轮:只留 kde,不再展示直方图边界/计数)
MONTHLY_COLS = ["base", "test", "base_sample", "test_sample", "psi"]
# 显示常量(裁决 2026-12-07 三轮:显示参数为工具内常量,不入 config)
FLOAT_FMT = "0.0000"  # float 显示 4 位小数,单元格值全精度不变
SCORE_FMT = "0.0"  # 分数列(q_low/q_high/spread/kde_x)显示 1 位小数,单元格值全精度不变
AXIS_PAD = 0.1  # bad_rate 折线图 y 轴:上界 min(全局最大+0.1,1),下界 max(全局最小-0.1,0)
DIST_COLORS = {"total": "#FF0000", "train": "#00B050", "test": "#0070C0", "oot": "#FFC000"}  # 红绿蓝黄
NOTE_HEADER = ["表头名", "含义", "备注"]
INFO_COLS = ["rank", "feature", "gain", "missing_rate", "iv_total", "iv_train_test",
             "iv_oot", "psi_train_test_vs_oot", "iv_decay_rate"]
SHAP_TRIAL_COLS = ["mean_shap_test", "mean_shap_oot", "mean_abs_shap_test", "mean_abs_shap_oot",
                   "share_test", "share_oot", "share_delta"]  # chosen trial drift_table 7 列
SHAP_CROSS_COLS = ["mean_share_delta", "max_share_delta"]  # cross_trial 2 列
# 各 sheet 口径表文案(表头名/含义/备注,1 指标 1 行,写在全部数据之后;同名异义在备注注明模块)
NOTE_PARAMS = [
    ("参数", "超参数名", "来源=超参挑选(hyperparam_choose)用户确认的chosen_params,正式建模评估(model_train_eval)训练用参数组"),
    ("值", "超参数取值", "chosen_params原值透传"),
    ("特征清单", "入模变量名清单", "来源=指标终筛(final_var_select)保留清单,顺序与入模顺序一致"),
]
NOTE_EFFECT = {
    "month": ("月份", "逐月效果模块:按data.month_col分组,month升序;Total行=全量群体"),
    "total": ("群体样本总数", "整体效果模块群体=test+oot合并(oot空集退化为test);逐月效果模块群体=全量train+test+oot,Total行=全量,逐月行=该月"),
    "bad": ("群体坏样本数", "标签=1计坏;群体口径同total行"),
    "bad_rate": ("群体整体坏率", "bad/total;群体口径同total行"),
    "ks": ("KS统计量", "score上计算,传-score(分数越大坏率越低);群体标签单一类别置null;群体口径同total行"),
    "auc": ("AUC", "口径同ks行"),
}
LIFT_NOTE = ("分数最低前{n}%样本坏率提升度",
             "前{n}%样本坏率/群体整体坏率,k=max(1,ceil({n}%×n));N来自search.lift_points;单类置null;群体口径同total行")


def _effect_notes(header):
    """模型效果口径表行:按实际表头逐列展开,lift_Npct 列从列名取 N(纯字符串抽取)"""
    rows = []
    for c in header:
        if c.startswith("lift_"):
            n = c[5:-3]
            rows.append((c, LIFT_NOTE[0].format(n=n), LIFT_NOTE[1].format(n=n)))
        else:
            rows.append((c, *NOTE_EFFECT[c]))
    return rows
NOTE_STABILITY = [
    ("指标", "PSI指标名", "psi_train_test/psi_train_oot/psi_test_oot三项;train分数等频binning.psi_bins箱定边界套两群体逐箱占比比较"),
    ("值", "PSI值", "PSI=Σ(a-e)ln(a/e),a/e为两群体逐箱占比,占比0取1e-6;null表示oot空集"),
    ("base", "PSI基准月", "相邻月份PSI模块=上一月;各月相对首月PSI模块=恒为首月;各月相对末月PSI模块=恒为末月"),
    ("test", "被比较月", "三月度模块通用:全量train+test+oot按data.month_col分组(升序)中的被比较月"),
    ("base_sample", "base月样本数", "该月全量train+test+oot样本数"),
    ("test_sample", "test月样本数", "该月全量train+test+oot样本数"),
    ("psi", "月度PSI值", "base月分数等频binning.psi_bins箱定边界套两群体;公式同「值」行;score无空值不设missing箱;单月三序列为空"),
]
NOTE_BIN = [
    ("群体", "群体名", "train/test/oot;oot空集或单类无oot行"),
    ("bin", "箱号", "各群体score升序等频binning.eval_bins箱,低分起1..n"),
    ("range", "分数区间", "[下界,上界),边界4位小数"),
    ("total", "箱内样本数", ""),
    ("bad", "箱内坏样本数", ""),
    ("bad_rate", "箱内坏率", "箱内bad/箱内total;bad_rate折线图y轴上界=min(全局最大bad_rate+0.1,1)、下界=max(全局最小bad_rate-0.1,0)"),
    ("cum_sample_ratio", "累计样本占比", "首箱至当前箱累计样本数/群体总样本数"),
    ("lift", "箱内坏率提升度", "箱内坏率/该群体整体坏率"),
]
NOTE_DIST = [
    ("群体", "群体名", "train/test/oot;null表示oot空集或单类"),
    ("q_low", "低分位分数", "分位点来自shape_rules.q_low;显示1位小数(值全精度不变)"),
    ("q_high", "高分位分数", "分位点来自shape_rules.q_high;显示1位小数(值全精度不变)"),
    ("spread", "分位跨度", "q_high-q_low;<shape_rules.spread_min命中「高度集中」;显示1位小数(值全精度不变)"),
    ("skew", "偏度", "scipy有偏偏度;|skew|>shape_rules.skew_max命中「长尾偏斜」"),
    ("pile_ratio", "单一整数分最大堆积占比", "最高频单一分数计数/群体样本数;>shape_rules.pile_max命中「边界堆积」"),
    ("shape", "分布形态标签", "三标签可并存「|」连接,均未命中「正常」"),
    ("rank", "排序性标签", "score升序等频binning.eval_bins箱坏率随分数上升非增→「单调递减」,否则「共n箱不单调」(n=相邻违反次数)"),
    ("kde_x", "核密度趋势线横坐标", "gaussian_kde在[min,max]100点等距网格;score单一唯一值置null;显示1位小数(值全精度不变);图1=total/train/test/oot四群体kde叠加(红/绿/蓝/黄),图2-4=各群体纯kde折线(绿/蓝/黄),不展示直方图"),
    ("kde_y", "核密度趋势线纵坐标", "density×n×bin_width缩放至计数量纲(上游信封口径不变);null同kde_x行;图数据块仅kde_x/kde_y两行"),
]
NOTE_INFO = [
    ("rank", "重要度名次", "gain降序名次,并列按入模顺序"),
    ("feature", "入模变量名", ""),
    ("gain", "最终模型gain重要度", "booster.feature_importance('gain',iteration=best_iteration),非预模型重要度宽表gain"),
    ("missing_rate", "缺失率", "本列及以下5列均纯抽取统计量宽表(stat_wide_merge),null透传不重复计算"),
    ("iv_total", "全量IV", "全量群体IV"),
    ("iv_train_test", "train+test IV", "base_data群体IV"),
    ("iv_oot", "oot IV", "oot群体IV"),
    ("psi_train_test_vs_oot", "train+test vs oot PSI", "基准train+test、对比oot"),
    ("iv_decay_rate", "IV衰减率", "(iv_oot-iv_train_test)/iv_train_test,正值=oot IV高于基准;iv_train_test≈0置null"),
    ("mean_shap_test", "test群体平均SHAP(带符号)", "本列及以下6列纯抄录SHAP贡献分析(shap_contrib_analysis)chosen trial drift_table(chosen trial=超参挑选hyperparam_choose确认trial_id),按feature对齐,null透传;公式口径见AGENT/modeling_agent.md「SHAP贡献分析」"),
    ("mean_shap_oot", "oot群体平均SHAP(带符号)", ""),
    ("mean_abs_shap_test", "test群体平均绝对SHAP", ""),
    ("mean_abs_shap_oot", "oot群体平均绝对SHAP", ""),
    ("share_test", "test群体内SHAP贡献占比", ""),
    ("share_oot", "oot群体内SHAP贡献占比", ""),
    ("share_delta", "SHAP贡献占比漂移", ""),
    ("mean_share_delta", "跨trial平均占比漂移", "本列与max_share_delta列纯抄录SHAP贡献分析cross_trial(TOP trials逐特征汇总),按feature对齐,null透传"),
    ("max_share_delta", "跨trial最大占比漂移", ""),
    ("LLM调整建议", "llm_advice.text按换行拆行逐行抄录", "来源=SHAP贡献分析llm_advice,标题行固定标注「仅参考建议，不构成决策」(AGENTS.md 3.1例外二)"),
]


def _cell(v):
    """null → 字符串 "null",其余原样写入"""
    return "null" if v is None else v


def _write_row(ws, r, row, fmt):
    """写一行:float 单元格套 4 位小数显示格式(值全精度不变),其余原样"""
    for c, v in enumerate(row):
        if isinstance(v, float):
            ws.write_number(r, c, v, fmt)
        else:
            ws.write(r, c, v)


def _table(ws, header, rows, fmt):
    """从 A1 写表头 + 数据行,返回数据行数"""
    _write_row(ws, 0, header, fmt)
    for i, row in enumerate(rows, start=1):
        _write_row(ws, i, row, fmt)
    return len(rows)


def _note_table(ws, r, rows, fmt):
    """口径表:表头名/含义/备注,1 指标 1 行,写在全部数据之后"""
    _write_row(ws, r, NOTE_HEADER, fmt)
    for i, row in enumerate(rows, start=r + 1):
        _write_row(ws, i, list(row), fmt)


def final_report(cfg, run_id):
    """读 model_train_eval/shap_contrib_analysis/hyperparam_choose 信封,6 sheet 固定顺序整合评估表与图,返回 (results, summary)"""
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
    fmt = wb.add_format({"num_format": FLOAT_FMT})
    score_fmt = wb.add_format({"num_format": SCORE_FMT})

    # a. 参数与特征:chosen_params 参数/值两列表 + features 清单
    ws = wb.add_worksheet(SHEETS[0])
    n = _table(ws, ["参数", "值"], [[k, _cell(v)] for k, v in res["chosen_params"].items()], fmt)
    ws.write(n + 2, 0, "特征清单")
    for i, f in enumerate(res["features"], start=n + 3):
        ws.write(i, 0, f)
    _note_table(ws, n + 3 + len(res["features"]), NOTE_PARAMS, fmt)

    # b. 模型效果:纯表两模块零计算纯抽取,无图
    # 模块1 整体效果=effect_overall 单行表(A1 表头+行1 数据);模块2 逐月效果=effect_monthly
    ws = wb.add_worksheet(SHEETS[1])
    overall = res["effect_overall"]
    _table(ws, list(overall.keys()), [[_cell(v) for v in overall.values()]], fmt)
    ws.write(3, 0, "逐月效果")
    monthly = res["effect_monthly"]
    header = list(monthly[0].keys())
    _write_row(ws, 4, header, fmt)
    for i, r in enumerate(monthly, start=5):
        _write_row(ws, i, [_cell(r[c]) for c in header], fmt)
    _note_table(ws, 5 + len(monthly), _effect_notes(header), fmt)

    # c. 模型稳定性:PSI 3 行表 + 柱状图 + 三月度明细表(五列 base/test/base_sample/test_sample/psi,带模块标题)
    ws = wb.add_worksheet(SHEETS[2])
    _table(ws, ["指标", "值"], [[k, _cell(metrics.get(k))] for k in PSI_KEYS], fmt)
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "PSI", "categories": [SHEETS[2], 1, 0, 3, 0],
                      "values": [SHEETS[2], 1, 1, 3, 1]})
    chart.set_title({"name": "PSI"})
    ws.insert_chart(0, 7, chart)  # 月度明细扩至 5 列(A-E),图右移避免遮挡
    r, last = 5, 3
    for key, title in MONTHLY_MODULES:
        ws.write(r, 0, title)
        _write_row(ws, r + 1, MONTHLY_COLS, fmt)
        rows = res["score_psi_monthly"][key]
        for i, d in enumerate(rows, start=r + 2):
            _write_row(ws, i, [_cell(d[c]) for c in MONTHLY_COLS], fmt)
        last = r + 1 + len(rows)
        r = last + 2
    _note_table(ws, last + 1, NOTE_STABILITY, fmt)

    # d. 分箱排序:bin_tables 三群体堆叠,oot 为 None 跳过该群体,附 bad_rate 折线图
    ws = wb.add_worksheet(SHEETS[3])
    rows, spans, rates = [], {}, []
    for s in SPLITS:
        bt = res["bin_tables"].get(s)
        if bt is None:
            continue
        start = len(rows) + 1  # 数据起始行(0 为表头)
        rows.extend([[s] + [_cell(r[c]) for c in BIN_COLS] for r in bt])
        spans[s] = (start, len(rows))
        rates.extend(r["bad_rate"] for r in bt)
    _table(ws, ["群体"] + BIN_COLS, rows, fmt)
    chart = wb.add_chart({"type": "line"})
    for s, (r0, r1) in spans.items():
        chart.add_series({"name": s, "categories": [SHEETS[3], r0, 1, r1, 1],
                          "values": [SHEETS[3], r0, 5, r1, 5]})
    chart.set_title({"name": "bad_rate"})
    # S2 轴界:显示参数工具内计算,全局最大/最小 bad_rate ± AXIS_PAD 后截断到 [0,1]
    chart.set_y_axis({"min": max(min(rates) - AXIS_PAD, 0.0),
                      "max": min(max(rates) + AXIS_PAD, 1.0)})
    ws.insert_chart(0, len(BIN_COLS) + 2, chart)
    _note_table(ws, len(rows) + 1, NOTE_BIN, fmt)

    # e. 分布统计:distribution_stats 三群体表 + spread 柱状图;
    # 4 图:图1=total/train/test/oot kde 叠加(红绿蓝黄),图2-4=各群体纯 kde 折线(绿蓝黄);
    # 图数据块转置 2 行(kde_x/kde_y),每块=标题+2 行数据+下方图(占 16 行),oot null 跳过该块
    ws = wb.add_worksheet(SHEETS[4])
    rows = []
    for s in SPLITS:
        d = res["distribution_stats"].get(s)
        rows.append([s] + ([_cell(d[c]) for c in DIST_COLS] if d is not None else ["null"] * len(DIST_COLS)))
    _table(ws, ["群体"] + DIST_COLS, rows, fmt)
    # 分数列(q_low/q_high/spread)覆写 1 位小数显示格式,单元格值全精度不变
    for name in ("q_low", "q_high", "spread"):
        c = DIST_COLS.index(name) + 1
        for i, row in enumerate(rows, start=1):
            if isinstance(row[c], float):
                ws.write_number(i, c, row[c], score_fmt)
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "spread", "categories": [SHEETS[4], 1, 0, 3, 0],
                      "values": [SHEETS[4], 1, 3, 3, 3]})
    chart.set_title({"name": "spread"})
    ws.insert_chart(5, 0, chart)  # 转置数据横排至 101 列,spread 图放统计表下方(行 5-20)
    r, kde_rows, avail, cmp_row = 22, {}, [], None  # 22 起避开 spread 图
    for s in ("total",) + SPLITS:
        dp = res["score_dist_plots"].get(s)
        if dp is None:
            continue
        n_kde = len(dp["kde_x"]) if dp["kde_x"] is not None else 0
        ws.write(r, 0, f"{s}分布图数据")
        block = [dp["kde_x"] if n_kde else ["null"], dp["kde_y"] if n_kde else ["null"]]
        for j, name in enumerate(PLOT_ROWS):
            _write_row(ws, r + 1 + j, [name] + block[j], score_fmt if name == "kde_x" else fmt)
        kde_rows[s] = (r + 1, r + 2, n_kde)  # kde_x/kde_y 行号,供图1/图2-4 引用
        avail.append(s)
        if s == "total":
            cmp_row = r + 4  # 图1 插 total 块下方,系列需全群体行号,循环后统一创建
        elif n_kde:
            line = wb.add_chart({"type": "line"})
            line.add_series({"name": f"{s}kde", "categories": [SHEETS[4], r + 1, 1, r + 1, n_kde],
                             "values": [SHEETS[4], r + 2, 1, r + 2, n_kde],
                             "line": {"color": DIST_COLORS[s]}})
            line.set_title({"name": f"{s} score分布"})
            ws.insert_chart(r + 4, 0, line)  # kde null 群体无图,块保留 null 行
        r += 20  # 标题 1 + 数据 2 + 空 1 + 图 16
    # 图1:全群体 kde 叠加,系列序 total/train/test/oot,仅含可得群体(kde null 的群体跳过)
    cmp_chart = wb.add_chart({"type": "line"})
    for s in avail:
        rx, ry, n_kde = kde_rows[s]
        if n_kde:
            cmp_chart.add_series({"name": s, "categories": [SHEETS[4], rx, 1, rx, n_kde],
                                  "values": [SHEETS[4], ry, 1, ry, n_kde],
                                  "line": {"color": DIST_COLORS[s]}})
    cmp_chart.set_title({"name": "/".join(avail) + " score分布"})
    ws.insert_chart(cmp_row, 0, cmp_chart)
    _note_table(ws, r, NOTE_DIST, fmt)

    # f. 入模变量信息:feature_info 纯表(rank 升序)+SHAP 9 列纯抄录(按 feature 对齐)+llm_advice 文本块,无图
    ws = wb.add_worksheet(SHEETS[5])
    info = res["feature_info"]
    shap = read_latest(run_id, "shap_contrib_analysis")["results"]
    chosen_id = read_latest(run_id, "hyperparam_choose")["results"]["trial_id"]
    trial = next(t for t in shap["trials"] if t["trial_id"] == chosen_id)
    # oot 空集/单类上游置 null(modeling_agent.md 口径):drift_table/cross_trial null → 9 列全 "null" 透传
    drift = {d["feature"]: d for d in trial["drift_table"] or []}
    cross = {d["feature"]: d for d in shap["cross_trial"] or []}
    rows = []
    for d in info:
        dt, ct = drift.get(d["feature"]), cross.get(d["feature"])
        rows.append([_cell(d[c]) for c in INFO_COLS]
                    + [_cell(dt[c]) if dt else "null" for c in SHAP_TRIAL_COLS]
                    + [_cell(ct[c]) if ct else "null" for c in SHAP_CROSS_COLS])
    _table(ws, INFO_COLS + SHAP_TRIAL_COLS + SHAP_CROSS_COLS, rows, fmt)
    r = len(info) + 2  # 宽表后空一行,llm_advice 标题行(带固定标注)
    advice = shap["llm_advice"]
    ws.write(r, 0, f"LLM调整建议({advice['note']})" if advice else "LLM调整建议")
    lines = advice["text"].splitlines() if advice else ["null"]
    for i, line in enumerate(lines, start=r + 1):
        ws.write_string(i, 0, line)
    _note_table(ws, r + len(lines) + 2, NOTE_INFO, fmt)

    wb.close()
    results = {"xlsx_path": str(xlsx_path), "sheets": SHEETS,
               "source_artifacts": [f"artifacts/{run_id}_model_train_eval.json",
                                    f"artifacts/{run_id}_shap_contrib_analysis.json",
                                    f"artifacts/{run_id}_hyperparam_choose.json"]}
    summary = {"sheets": len(SHEETS), "xlsx_path": str(xlsx_path)}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, final_report, param_keys=[])