# -*- coding: utf-8 -*-
# tools/final_report.py — 最终报告(final_report),口径见 AGENT/analysis_agent.md「步骤详细口径」
# 读正式建模评估(model_train_eval)信封,分 sheet 整合评估表与图,产 reports/{run_id}_final_report.xlsx
# 三轮裁决(2026-12-07):6 数据 sheet=参数与特征/模型效果/模型稳定性/分箱排序/分布统计/入模变量信息;
# 二轮样式裁决(2026-12-17):口径表全部汇总到第 7 个 sheet「口径」(所属sheet/表头名/含义/备注,1 指标 1 行,按原 sheet 顺序);
# float 单元格显示 4 位小数(值与信封全精度不变);月度 PSI 五列 base/test/base_sample/test_sample/psi;
# bad_rate 折线图轴界±AXIS_PAD;分布统计 4 图(图1 全群体 kde 叠加红绿蓝黄,图2-4 各群体纯 kde 折线),图数据块转置 2 行(kde_x/kde_y);
# 分数列(q_low/q_high/spread/kde_x)显示 1 位小数(SCORE_FMT,值全精度不变)
# 样式裁决(2026-12-17):纯显示层,数值与信封不动;表头深蓝白字加粗,全二维表居中+淡灰所有框线,自适应列宽;
# 不冻结首行;全 sheet 隐藏网格线,有文字单元格(含模块标题)淡灰所有框线;
# 口径表斜体深灰、含义/备注固定宽换行;lift 多分位归并一行;
# bad_rate 数据条按群体独立刻度(逐月红/train蓝/test红/oot红);PSI 红白绿色阶中点绝对值 0.1;图表统一美化;
# kde 分布图横轴标签旋转 45°、每 10 点显示 1 标签,图宽 1200 高 320(拉长防横轴挤压);
# 样式三轮裁决(2026-12-17):口径表只解释 sheet 内实际展示的表头,分箱排序 lift 列不展示、口径行移除;
# 样式四轮裁决(2026-12-17):口径 sheet 置首,列序=表头名/含义/备注/所属sheet,所属sheet 列超链接跳转对应 sheet A1,正文黑字不斜体;
# 样式五轮裁决(2026-12-17):参数与特征口径三行归并一行(参数/值键值对表+特征清单块),只改口径文案不动数据 sheet 布局
# 本步零 config 键(param_keys=[]);依赖 xlsxwriter,缺失 → tool_missing 信封(退出码 3,hint 给安装命令)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/ 入 path,供 common.artifact 导入

from common.artifact import cli_main, print_status, read_latest, write_artifact

STEP = "final_report"
TOOL = "tools/final_report.py"
SHEETS = ["参数与特征", "模型效果", "模型稳定性", "分箱排序", "分布统计", "入模变量信息"]  # 数据 sheet 注册表
NOTE_SHEET = "口径"  # 口径汇总 sheet,置首(四轮裁决);信封 sheets=[NOTE_SHEET]+SHEETS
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
NOTE_HEADER = ["表头名", "含义", "备注", "所属sheet"]  # 口径 sheet 表头(四轮:所属sheet 移末列并加超链接)
# 显示样式常量(裁决 2026-12-17:纯显示层,不入 config)
BORDER_COLOR = "#D9D9D9"  # 二维表淡灰所有框线
HDR_BG = "#1F4E79"  # 数据表头深蓝底白字加粗
NOTE_WIDTHS = (45, 70)  # 口径 sheet 含义/备注列固定宽+自动换行
BAR_COLORS = {"train": "#0070C0", "test": "#FF0000", "oot": "#FF0000"}  # 分箱排序 bad_rate 数据条按群体
MONTH_BAR = "#FF0000"  # 逐月效果 bad_rate 数据条红
PSI_SCALE = {"min_color": "#63BE7B", "mid_color": "#FFFFFF", "max_color": "#F8696B",
             "mid_type": "num", "mid_value": 0.1}  # 红白绿色阶:低绿→0.1白→高红
CHART_BLUE = "#0070C0"  # PSI/spread 柱状图主题蓝
INFO_COLS = ["rank", "feature", "gain", "missing_rate", "iv_total", "iv_train_test",
             "iv_oot", "psi_train_test_vs_oot", "iv_decay_rate"]
# 各 sheet 口径表文案(表头名/含义/备注,1 指标 1 行,汇总到口径 sheet 并前置所属sheet列;同名异义在备注注明模块)
NOTE_PARAMS = [
    # 五轮裁决:参数/值键值对表与特征清单块归并一行解释(同 lift 归并先例)
    ("参数/值、特征清单", "超参数名与取值键值对表;入模变量名清单",
     "参数/值来源=超参挑选(hyperparam_choose)用户确认的chosen_params,正式建模评估(model_train_eval)训练用参数组,值原值透传;"
     "特征清单来源=指标终筛(final_var_select)保留清单,顺序与入模顺序一致"),
]
NOTE_EFFECT = {
    "month": ("月份", "逐月效果模块:按data.month_col分组,month升序;Total行=全量群体"),
    "total": ("群体样本总数", "整体效果模块群体=test+oot合并(oot空集退化为test);逐月效果模块群体=全量train+test+oot,Total行=全量,逐月行=该月"),
    "bad": ("群体坏样本数", "标签=1计坏;群体口径同total行"),
    "bad_rate": ("群体整体坏率", "bad/total;群体口径同total行"),
    "ks": ("KS统计量", "score上计算,传-score(分数越大坏率越低);群体标签单一类别置null;群体口径同total行"),
    "auc": ("AUC", "口径同ks行"),
}
def _effect_notes(header):
    """模型效果口径表行:按实际表头逐列展开;多个 lift_Npct 仅分位点不同,归并一行(N 从列名纯字符串抽取)"""
    rows, lifts = [], []
    for c in header:
        if c.startswith("lift_"):
            lifts.append(c)
        else:
            rows.append((c, *NOTE_EFFECT[c]))
    if lifts:
        ns = "/".join(c[5:-3] for c in lifts)
        rows.append(("/".join(lifts),
                     f"分数最低前N%样本坏率提升度,N={ns}",
                     "前N%样本坏率/群体整体坏率,k=max(1,ceil(N%×n));N来自search.lift_points,取自列名;单类置null;群体口径同total行"))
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
]


def _cell(v):
    """null → 字符串 "null",其余原样写入"""
    return "null" if v is None else v


def _disp_len(v):
    """显示宽度估算:float 按 4 位小数计,CJK 字符计 2"""
    s = f"{v:.4f}" if isinstance(v, float) else str(v)
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _write_row(ws, r, row, fmt, txt, widths):
    """写一行:float 套数值显示格式(值全精度不变),其余文本格式;均居中+框线,顺带记录列宽"""
    for c, v in enumerate(row):
        if isinstance(v, float):
            ws.write_number(r, c, v, fmt)
        else:
            ws.write(r, c, v, txt)
        widths[c] = max(widths.get(c, 0), _disp_len(v))


def _table(ws, header, rows, F, widths):
    """从 A1 写表头(深蓝白字加粗) + 数据行,返回数据行数"""
    _write_row(ws, 0, header, F["hdr"], F["hdr"], widths)
    for i, row in enumerate(rows, start=1):
        _write_row(ws, i, row, F["num"], F["txt"], widths)
    return len(rows)


def _apply_widths(ws, widths):
    """自适应列宽(下限 8 上限 30)"""
    for c, w in widths.items():
        ws.set_column(c, c, min(max(w + 2, 8), 30))


def _style_chart(chart):
    """图表通用美化:统一尺寸/图例置底/去图表边框/淡灰网格线"""
    chart.set_size({"width": 600, "height": 300})
    chart.set_legend({"position": "bottom"})
    chart.set_chartarea({"border": {"none": True}})
    chart.set_y_axis({"major_gridlines": {"visible": True, "line": {"color": BORDER_COLOR}}})


def _style_kde_chart(chart):
    """kde 分布图专项:拉长至 1200x320,横轴标签旋转 45°、每 10 点显示 1 标签,防横轴文本挤压"""
    _style_chart(chart)
    chart.set_size({"width": 1200, "height": 320})
    chart.set_x_axis({"num_font": {"rotation": -45}, "interval_unit": 10})


def final_report(cfg, run_id):
    """读 model_train_eval 信封,口径 sheet 置首 + 6 数据 sheet 固定顺序整合评估表与图,返回 (results, summary)"""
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
    # 格式族:全二维表居中+淡灰所有框线;数据表头深蓝白字加粗;口径正文黑字不斜体(四轮裁决)
    base = {"align": "center", "valign": "vcenter", "border": 1, "border_color": BORDER_COLOR}
    F = {"num": wb.add_format({**base, "num_format": FLOAT_FMT}),
         "score": wb.add_format({**base, "num_format": SCORE_FMT}),
         "txt": wb.add_format(base),
         "hdr": wb.add_format({**base, "bold": True, "font_color": "#FFFFFF", "bg_color": HDR_BG}),
         "title": wb.add_format({"bold": True, "border": 1, "border_color": BORDER_COLOR}),
         "note": wb.add_format(base),
         "note_wrap": wb.add_format({**base, "text_wrap": True})}
    note_rows = []  # 口径行汇总:(表头名, 含义, 备注, 所属sheet),按数据 sheet 顺序
    # 口径 sheet 最先创建=tab 置首(内容待六数据 sheet 收集完后写入)
    ws_note = wb.add_worksheet(NOTE_SHEET)
    ws_note.hide_gridlines(2)

    # a. 参数与特征:chosen_params 参数/值两列表 + features 清单
    ws = wb.add_worksheet(SHEETS[0])
    ws.hide_gridlines(2)
    widths = {}
    n = _table(ws, ["参数", "值"], [[k, _cell(v)] for k, v in res["chosen_params"].items()], F, widths)
    ws.write(n + 2, 0, "特征清单", F["title"])
    for i, f in enumerate(res["features"], start=n + 3):
        ws.write(i, 0, f, F["txt"])
        widths[0] = max(widths.get(0, 0), _disp_len(f))
    note_rows += [(*row, SHEETS[0]) for row in NOTE_PARAMS]
    _apply_widths(ws, widths)

    # b. 模型效果:纯表两模块零计算纯抽取,无图
    # 模块1 整体效果=effect_overall 单行表(A1 表头+行1 数据);模块2 逐月效果=effect_monthly
    ws = wb.add_worksheet(SHEETS[1])
    ws.hide_gridlines(2)
    widths = {}
    overall = res["effect_overall"]
    _table(ws, list(overall.keys()), [[_cell(v) for v in overall.values()]], F, widths)
    ws.write(3, 0, "逐月效果", F["title"])
    monthly = res["effect_monthly"]
    header = list(monthly[0].keys())
    _write_row(ws, 4, header, F["hdr"], F["hdr"], widths)
    for i, r in enumerate(monthly, start=5):
        _write_row(ws, i, [_cell(r[c]) for c in header], F["num"], F["txt"], widths)
    bc = header.index("bad_rate")
    ws.conditional_format(5, bc, 4 + len(monthly), bc, {"type": "data_bar", "bar_color": MONTH_BAR})
    note_rows += [(*row, SHEETS[1]) for row in _effect_notes(header)]
    _apply_widths(ws, widths)

    # c. 模型稳定性:PSI 3 行表 + 柱状图 + 三月度明细表(五列 base/test/base_sample/test_sample/psi,带模块标题)
    ws = wb.add_worksheet(SHEETS[2])
    ws.hide_gridlines(2)
    widths = {}
    _table(ws, ["指标", "值"], [[k, _cell(metrics.get(k))] for k in PSI_KEYS], F, widths)
    ws.conditional_format(1, 1, 3, 1, {"type": "3_color_scale", **PSI_SCALE})
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "PSI", "categories": [SHEETS[2], 1, 0, 3, 0],
                      "values": [SHEETS[2], 1, 1, 3, 1], "fill": {"color": CHART_BLUE}})
    chart.set_title({"name": "PSI"})
    _style_chart(chart)
    ws.insert_chart(0, 7, chart)  # 月度明细扩至 5 列(A-E),图右移避免遮挡
    r, last = 5, 3
    for key, title in MONTHLY_MODULES:
        ws.write(r, 0, title, F["title"])
        _write_row(ws, r + 1, MONTHLY_COLS, F["hdr"], F["hdr"], widths)
        rows = res["score_psi_monthly"][key]
        for i, d in enumerate(rows, start=r + 2):
            _write_row(ws, i, [_cell(d[c]) for c in MONTHLY_COLS], F["num"], F["txt"], widths)
        if rows:
            ws.conditional_format(r + 2, 4, r + 1 + len(rows), 4, {"type": "3_color_scale", **PSI_SCALE})
        last = r + 1 + len(rows)
        r = last + 2
    note_rows += [(*row, SHEETS[2]) for row in NOTE_STABILITY]
    _apply_widths(ws, widths)

    # d. 分箱排序:bin_tables 三群体堆叠,oot 为 None 跳过该群体,附 bad_rate 折线图
    ws = wb.add_worksheet(SHEETS[3])
    ws.hide_gridlines(2)
    widths = {}
    rows, spans, rates = [], {}, []
    for s in SPLITS:
        bt = res["bin_tables"].get(s)
        if bt is None:
            continue
        start = len(rows) + 1  # 数据起始行(0 为表头)
        rows.extend([[s] + [_cell(r[c]) for c in BIN_COLS] for r in bt])
        spans[s] = (start, len(rows))
        rates.extend(r["bad_rate"] for r in bt)
    _table(ws, ["群体"] + BIN_COLS, rows, F, widths)
    # bad_rate 数据条按群体独立刻度:train 蓝/test 红/oot 红
    for s, (r0, r1) in spans.items():
        ws.conditional_format(r0, 5, r1, 5, {"type": "data_bar", "bar_color": BAR_COLORS[s]})
    chart = wb.add_chart({"type": "line"})
    for s, (r0, r1) in spans.items():
        chart.add_series({"name": s, "categories": [SHEETS[3], r0, 1, r1, 1],
                          "values": [SHEETS[3], r0, 5, r1, 5],
                          "line": {"color": DIST_COLORS[s]}})
    chart.set_title({"name": "bad_rate"})
    _style_chart(chart)
    # S2 轴界:显示参数工具内计算,全局最大/最小 bad_rate ± AXIS_PAD 后截断到 [0,1]
    chart.set_y_axis({"min": max(min(rates) - AXIS_PAD, 0.0),
                      "max": min(max(rates) + AXIS_PAD, 1.0)})
    ws.insert_chart(0, len(BIN_COLS) + 2, chart)
    note_rows += [(*row, SHEETS[3]) for row in NOTE_BIN]
    _apply_widths(ws, widths)

    # e. 分布统计:distribution_stats 三群体表 + spread 柱状图;
    # 4 图:图1=total/train/test/oot kde 叠加(红绿蓝黄),图2-4=各群体纯 kde 折线(绿蓝黄);
    # 图数据块转置 2 行(kde_x/kde_y),每块=标题+2 行数据+下方图(占 16 行),oot null 跳过该块
    ws = wb.add_worksheet(SHEETS[4])
    ws.hide_gridlines(2)
    widths = {}
    rows = []
    for s in SPLITS:
        d = res["distribution_stats"].get(s)
        rows.append([s] + ([_cell(d[c]) for c in DIST_COLS] if d is not None else ["null"] * len(DIST_COLS)))
    _table(ws, ["群体"] + DIST_COLS, rows, F, widths)
    # 分数列(q_low/q_high/spread)覆写 1 位小数显示格式,单元格值全精度不变
    for name in ("q_low", "q_high", "spread"):
        c = DIST_COLS.index(name) + 1
        for i, row in enumerate(rows, start=1):
            if isinstance(row[c], float):
                ws.write_number(i, c, row[c], F["score"])
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"name": "spread", "categories": [SHEETS[4], 1, 0, 3, 0],
                      "values": [SHEETS[4], 1, 3, 3, 3], "fill": {"color": CHART_BLUE}})
    chart.set_title({"name": "spread"})
    _style_chart(chart)
    ws.insert_chart(5, 0, chart)  # 转置数据横排至 101 列,spread 图放统计表下方(行 5-20)
    r, kde_rows, avail, cmp_row = 22, {}, [], None  # 22 起避开 spread 图
    for s in ("total",) + SPLITS:
        dp = res["score_dist_plots"].get(s)
        if dp is None:
            continue
        n_kde = len(dp["kde_x"]) if dp["kde_x"] is not None else 0
        ws.write(r, 0, f"{s}分布图数据", F["title"])
        block = [dp["kde_x"] if n_kde else ["null"], dp["kde_y"] if n_kde else ["null"]]
        for j, name in enumerate(PLOT_ROWS):
            _write_row(ws, r + 1 + j, [name] + block[j],
                       F["score"] if name == "kde_x" else F["num"], F["txt"], widths)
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
            _style_kde_chart(line)
            ws.insert_chart(r + 4, 0, line)  # kde null 群体无图,块保留 null 行
        r += 20  # 标题 1 + 数据 2 + 空 1 + 图 16(图高 320px=16 行,恰好不遮下一块)
    # 图1:全群体 kde 叠加,系列序 total/train/test/oot,仅含可得群体(kde null 的群体跳过)
    cmp_chart = wb.add_chart({"type": "line"})
    for s in avail:
        rx, ry, n_kde = kde_rows[s]
        if n_kde:
            cmp_chart.add_series({"name": s, "categories": [SHEETS[4], rx, 1, rx, n_kde],
                                  "values": [SHEETS[4], ry, 1, ry, n_kde],
                                  "line": {"color": DIST_COLORS[s]}})
    cmp_chart.set_title({"name": "/".join(avail) + " score分布"})
    _style_kde_chart(cmp_chart)
    ws.insert_chart(cmp_row, 0, cmp_chart)
    note_rows += [(*row, SHEETS[4]) for row in NOTE_DIST]
    _apply_widths(ws, widths)

    # f. 入模变量信息:feature_info 纯表(rank 升序),无图
    ws = wb.add_worksheet(SHEETS[5])
    ws.hide_gridlines(2)
    widths = {}
    info = res["feature_info"]
    _table(ws, INFO_COLS, [[_cell(d[c]) for c in INFO_COLS] for d in info], F, widths)
    note_rows += [(*row, SHEETS[5]) for row in NOTE_INFO]
    _apply_widths(ws, widths)

    # g. 口径(sheet 已置首创建):六数据 sheet 口径表汇总(表头名/含义/备注/所属sheet),按原 sheet 顺序;
    # 黑字不斜体,含义/备注固定宽换行;所属sheet 列内部超链接跳转对应 sheet A1
    _write_row(ws_note, 0, NOTE_HEADER, F["hdr"], F["hdr"], {})
    for i, row in enumerate(note_rows, start=1):
        for c, v in enumerate(row[:3]):
            ws_note.write(i, c, v, F["note_wrap"] if c in (1, 2) else F["note"])
        ws_note.write_url(i, 3, f"internal:'{row[3]}'!A1", F["note"], string=row[3])
        lines = max((_disp_len(row[1]) + NOTE_WIDTHS[0] - 1) // NOTE_WIDTHS[0],
                    (_disp_len(row[2]) + NOTE_WIDTHS[1] - 1) // NOTE_WIDTHS[1], 1)
        ws_note.set_row(i, 15 * lines)
    ws_note.set_column(0, 0, 34)  # 表头名列:容纳 lift 归并行最长列名
    ws_note.set_column(1, 1, NOTE_WIDTHS[0])
    ws_note.set_column(2, 2, NOTE_WIDTHS[1])
    ws_note.set_column(3, 3, 16)

    wb.close()
    results = {"xlsx_path": str(xlsx_path), "sheets": [NOTE_SHEET] + SHEETS,
               "source_artifacts": [f"artifacts/{run_id}/{run_id}_model_train_eval.json"]}
    summary = {"sheets": len(SHEETS) + 1, "xlsx_path": str(xlsx_path)}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, final_report, param_keys=[])