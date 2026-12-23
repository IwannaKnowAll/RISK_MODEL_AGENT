# -*- coding: utf-8 -*-
"""生成 文档包_L0_L1_L2.md。

L0/L1 从 AGENTS.md 与 项目文档.md 实时照录,L2 契约与真实样例为脚本内静态模板;
生成结果头部标注生成时间与源 commit。本脚本不新增规则,仅重组照录。
用法:python scripts/gen_doc_package.py
"""
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "文档包_L0_L1_L2.md"


def read_text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def git_commit():
    """读 .git/HEAD 取当前 commit 短哈希(不依赖 git 二进制,兼容沙箱/架构环境)"""
    try:
        ref = (ROOT / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        if ref.startswith("ref: "):
            name = ref[5:]
            path = ROOT / ".git" / name
            if path.exists():
                return path.read_text(encoding="utf-8").strip()[:7]
            # loose ref 不存在时查 packed-refs(git gc/push 后分支 ref 会被打包)
            packed = ROOT / ".git" / "packed-refs"
            if packed.exists():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + name):
                        return line.split()[0][:7]
            return "未知 commit"
        return ref[:7]
    except Exception:
        return "无 git 仓库"


def extract_table(md, header_cells):
    """定位表头行与后续连续管道行,返回表格行列表(含表头与分隔行)"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        if [c.strip() for c in line.strip().strip("|").split("|")] == header_cells:
            rows = [line]
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(lines[j])
                j += 1
            return rows
    raise RuntimeError(f"未找到表头 {header_cells} 的表格")


def extract_section(md, start, end=None):
    """提取 start 行之后、end 行(不含)之前的行列表"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == start:
            block = []
            for j in range(i + 1, len(lines)):
                if end and lines[j].strip() == end:
                    break
                block.append(lines[j])
            return block
    raise RuntimeError(f"未找到段落起点 {start}")


def extract_fenced(md, after_line):
    """提取 after_line 之后第一个 ``` 围栏内的内容行"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == after_line:
            for j in range(i + 1, len(lines)):
                if lines[j].strip().startswith("```"):
                    block = []
                    for k in range(j + 1, len(lines)):
                        if lines[k].strip().startswith("```"):
                            return block
                        block.append(lines[k])
    raise RuntimeError(f"未找到 {after_line} 后的围栏块")


def first_line_starting(md, prefix):
    for line in md.splitlines():
        if line.strip().startswith(prefix):
            return line
    raise RuntimeError(f"未找到以 {prefix} 开头的行")


HEADER = """# 分层文档包:L0 意图 / L1 事实表 / L2 步骤契约

用途:供 LLM 搭建基座的分层输入包。本文件由 scripts/gen_doc_package.py 生成,勿手改;改事实源后重跑生成器。
生成时间:{now}
源 commit:{commit}
事实源:AGENTS.md、项目文档.md、AGENT/*.md、todo_list.md;本包不新增规则,仅重组照录。
样例来源:run 20261130_131625 真实落库信封(摘录、脱敏);未执行步骤标「未执行,无真实样例」。"""

IMPLEMENT_STATE = """实现状态注(2026-12-07 核验,随分支实现进度手工更新):
- 原 18 步 WORKFLOW 确定性节点全部已实现(含 final_report,进度与口径见 确定性节点list.md);SHAP贡献分析(shap_contrib_analysis)新步文档轮已落、实现待做(2026-12-07);mock_mode=true 时 tool_runner 路由到 tools/mocks/ 同名镜像
- score 评估体系已落地:calc_score/eval_tables 通用函数,寻参与建模评估指标统一 score 口径(expn=150/intv=300/eps=1e-6),final_report 产 6 sheet xlsx(裁决 2026-12-07)
- 通用工具文件清单(list_files)tools/common/list_files.py 已实现,不入 WORKFLOW"""

L2_TEMPLATE = """## L2 步骤契约(19 步全展开)

通用协议(适用全部步骤;不在此复述,详见 AGENTS.md「工具调用协议」「产物落库协议」「缺工具处理协议」):
- CLI 形式与上游依赖检索:AGENTS.md 4.1、4.2
- 信封 schema、status 取值、退出码、失败信封位置:AGENTS.md 5.2、5.3、4.4
- 缺参引导与缺工具处理:AGENTS.md 6 与 AGENT/main_agent.md「缺参引导」

### 1. 数据窥探(data_peek)

- 步骤名:数据窥探(data_peek);预处理 Agent;tools/csv_peek.py
- 输入:三类原始文件路径(--input 直传,一次一文件,多文件分别调用);config peek_rows(默认 5)
- 处理:只读前 peek_rows 行(nrows 限内存)+ 完整列名 + dtype(样本推断);总行数只读最窄列计数;体积取磁盘 stat;全量内存按固定公式预估 n_rows×(8+Σ列宽),单位自适应
- 输出:{run_id}_data_peek.json;多次调用按 file_key(文件名去扩展名)合并 results 进同一信封,同文件重跑覆盖更新
- 失败:文件缺失 → error(退出码 2);类型不支持 → invalid_data(退出码 4);失败信封落 runs/{run_id}/errors/{run_id}_data_peek.json
- 真实样例(摘录,run 20261130_131625,源 runs/20261130_131625/artifacts/20261130_131625_data_peek.json;路径相对化,身份证/手机号哈希脱敏):

```json
{
  "run_id": "20261130_131625",
  "step": "data_peek",
  "tool": "tools/csv_peek.py",
  "status": "success",
  "params": {"peek_rows": 5, "input": "开发时参考/data/data_X1_指标入模.csv"},
  "results": {
    "data_X1_指标入模": {
      "path": "开发时参考/data/data_X1_指标入模.csv",
      "n_rows": 1499997,
      "n_columns": 24,
      "file_size_human": "668.48MB",
      "columns": [
        {"name": "test_id", "dtype": "int64"},
        {"name": "idnumber", "dtype": "str"}
      ],
      "preview": [
        {"test_id": 1303269, "idnumber": "<脱敏>", "mobile": "<脱敏>", "ds": 20260225, "f1": 0.3047170798, "f14": -999.0},
        {"test_id": 1322189, "idnumber": "<脱敏>", "mobile": "<脱敏>", "ds": 20250728, "f1": -0.1848623635, "f14": -0.8137727282}
      ],
      "row_count_method": "usecols:test_id",
      "est_full_memory_human": "517.84MB~517.84MB"
    }
  },
  "summary": {"files_done": ["data_X1_指标入模", "data_Y_1498997", "同盾外_score_1499997"], "n_rows": 1499997, "n_columns": 9}
}
```

注:columns 原长 24 留前 2;preview 原长 5 留前 2 且每行仅保留部分列;results 原含 3 个 file_key 留 1;summary.n_rows/n_columns 为最后一次调用文件的值(信封合并语义)。

- 禁止项:全量读取数据(行数/体积/内存均走元数据或窄列);职责边界未提到的操作禁止执行

### 2. 列角色推断(column_role_infer)

- 步骤名:列角色推断(column_role_infer);预处理 Agent(用户确认);无计算(LLM 仅语义归属),tool 记 agents/preprocess_agent.py
- 输入:data_peek 信封 + 指标字典 + config + 跨 run 历史确认记录(扫 runs/*/artifacts/*_column_role_infer.json 取 user_confirmed=true,run_id 倒序);首调必传 data_y(file_key),可选 data_x
- 处理:双通路——通路1(默认)内部 LLM 按字段名语义+字典+peek+config+历史记录归 8 值枚举(test_id/id_number/ds/mobile/target/month/feature/exclude),每条附 basis;通路2 mode=manual 空表用户批量归入;确定性覆盖优先级=规范名命中 > config target_col/month_col > 字典成员→feature > LLM;兜底 X 判不出→feature、Y 判不出→target;字典缺失列标 feature+suspect=true 置顶;决策点单卡五列(所属文件/原始列名/角色/连接键/新列名),确认后生成 column_mapping 写 run 级 config
- 输出:{run_id}_column_role_infer.json;results={phase(roles_pending/confirmed), column_roles:[{file_key,column,role,join_key,new_name,suspect,basis,source}], key_matrix(文件×键可用性矩阵 {file_key:{规范键名:true/false}},由角色表确定性派生,供确认卡辅助展示), user_confirmed};join_key 枚举 not_key/x_join_x/y_join_x/x_join_x+y_join_x
- 失败:缺 data_y 登记 → error(missing_param);确认校验失败(target 非恰 1 列、month 与 ds 约束、四身份列同缺、连接键并集覆盖不满足——每个 x 键存在于至少一个 X 且每个 X 至少 1 个可用 x 键、y 键存在于 Y 与至少一个 X、跨 X 同名指标冲突等)→ 提示改标或 invalid_data;user_confirmed=false 时主 Agent 停止调度等确认
- 真实样例(摘录,run 20261130_131625,源 runs/20261130_131625/artifacts/20261130_131625_column_role_infer.json):

```json
{
  "run_id": "20261130_131625",
  "step": "column_role_infer",
  "tool": "agents/preprocess_agent.py",
  "status": "success",
  "params": {"mode": "infer", "data_y": "data_Y_1498997", "data_x": ["data_X1_指标入模", "同盾外_score_1499997"]},
  "results": {
    "phase": "confirmed",
    "column_roles": [
      {"file_key": "data_X1_指标入模", "column": "idnumber", "role": "id_number", "join_key": "x_join_x+y_join_x", "new_name": "id_number", "suspect": false, "basis": "列名 idnumber 对应身份证字段，且样本为哈希串形态。", "source": "user_modified"},
      {"file_key": "data_Y_1498997", "column": "apply_date", "role": "ds", "join_key": "x_join_x+y_join_x", "new_name": "ds", "suspect": false, "basis": "列名 apply_date 表示申请日期，且样本 20260225 为日期形态，归 ds。", "source": "user_modified"}
    ],
    "user_confirmed": true
  },
  "summary": {"n_columns": 37, "n_suspect": 0, "mode": "infer", "n_confirmed": 37, "n_user_modified": 11}
}
```

注:column_roles 原长 37 留 2;results 另含 naming_rules(列名规则总结,5 条)未摘录。本 run 无 month 列,确认时写 month_derive_from="ds" 供清洗派生。

- 禁止项:必须环节不提供跳过;exclude 禁止 LLM 推断,仅用户下拉;禁止数值计算;主 Agent 禁止代填 decisions、禁止抢跑下游;不改 default_config.json;target/month/feature/exclude 强制 not_key

### 3. 拼表前清洗(pre_join_clean)

- 步骤名:拼表前清洗(pre_join_clean);预处理 Agent;tools/data_clean.py
- 输入:原始 data_X/data_Y;run 级 config(column_mapping、clean_rules、ds_cols、month_derive_from);column_role_infer 产物(取 feature 列 new_name)
- 处理:先按 column_mapping 逐文件改名;仅对 feature 列按 clean_rules(col_pattern 子串匹配 + values)将特殊值转 np.nan;ds_cols 日期列统一转 %Y%m%d(8 位整型日期按 %Y%m%d 显式解析,防 epoch 误读);month_derive_from 非空时从 ds 派生 month(%Y%m 整型)写入 runs/{run_id}/data/{run_id}_Y_Cleaned.csv
- 输出:成功产 artifact {run_id}_pre_join_clean.json(清洗摘要:逐文件 clean_rules 命中、ds 转换、month 派生)+ runs/{run_id}/data/{run_id}_X_Cleaned<file_key>.csv(逐 X 文件)与 runs/{run_id}/data/{run_id}_Y_Cleaned.csv
- 失败:失败信封落 runs/{run_id}/errors/{run_id}_pre_join_clean.json;月份派生源列存在空值 → invalid_data
- 真实样例(摘录,run 20261130_131625;该 run 时清洗摘要随宽表连接信封落库,现行口径随本步 artifact 落库,结构一致;源 runs/20261130_131625/artifacts/20261130_131625_data_join.json results.clean_summary 的 data_Y 段):

```json
{
  "data_Y_1498997": {
    "n_rows": 1498997,
    "n_columns": 4,
    "clean_rules": [
      {"col_pattern": "f0", "values": [-999, -1111], "matched_cols": [], "n_replaced": 0},
      {"col_pattern": "score", "values": [0], "matched_cols": [], "n_replaced": 0}
    ],
    "ds_cols_converted": ["ds"],
    "month_derived": {"from": "ds", "n_rows": 1498997}
  }
}
```

注:本 run 两条默认 clean_rules 未命中任何列(实际列名 f1~f20/fuzhu_*_s/zc 不含 f0/score 子串),特殊值清洗未生效,preview 中 -999 哨兵值仍在指标内;如需生效须由客户输入匹配实际列名的规则沉淀进 config。

- 禁止项:特殊值清洗仅限 feature 列;规则/列名一律读 config 不得硬编码;缺工具不得现场写替代清洗代码

### 4. 宽表连接(data_join)

- 步骤名:宽表连接(data_join);预处理 Agent;tools/data_join.py
- 输入:pre_join_clean 产出的清洗 csv 文件(例外:直读清洗文件,不检索 artifact,见 AGENTS.md 4.2);config x_join_x_keys/y_join_x_keys/split_col/month_col/target_col
- 处理:正式连接先各 data_X 按 x_join_x_keys 顺序累积 inner join(基文件=可用 x 键最多的 X,并列按 config 登记顺序取先;每步连接键=该文件可用键 ∩ 累积键集,允许部分键文件,交集为空 → invalid_data),再以 data_Y 为基表按 y_join_x_keys 连接;复合键按列列表 merge,不做键值归一化;快速预检(--precheck)一律只预检不进正式连接(含单 X、全匹配情形):按正式连接同一顺序、同一每步键集逐步算匹配率,一律落 phase=precheck_pending 不落 csv,报告由 build_precheck_report 产出(与拼表前预检 role_precheck 共享单源),是否正式连接由用户裁决(决策点,不设硬阈值;改标重跑或明确继续后 force 跳过);正式连接按 split_col 整型切分点派生 split 列(month<=切分点→base_data,>→test_data);强制数据体检(行数、split 样本量、各月样本量、坏率)
- 输出:{run_id}_data_join.json + runs/{run_id}/data/{run_id}_joined.csv(仅 joined 落 csv);results={phase(precheck_pending/joined);precheck_pending 含预检报告 files(文件清单 rows/cols/可用键子集/order,X 按连接序 1 起、Y 末位)、x_join_steps(含基表全量 X 连接步,每步含 keys 与累积宽表 wide_rows/wide_cols)、y_match(Y left join 匹配率与最终宽表 shape,实际 merge 取 shape 不落地);joined 含 wide_path、n_rows、n_features、join_details(逐文件匹配明细,每步含 keys,X 步含 wide_rows/wide_cols)、target_dist、health};调度器完成判定特判:phase=joined 才算 data_join 完成(precheck_pending 不算);清洗摘要见拼表前清洗(pre_join_clean)产物;此后全部步骤只读宽表
- 失败:键缺失、键交集为空、重复匹配(各 X 按其可用 x 键子集查)、非法角色作键 → invalid_data(退出码 4),提示回角色卡改标重跑;标签非 0/1 → invalid_data 终止;匹配率 <100% 展示差异转交用户判断(决策点,不设硬阈值、不写 config)
- 真实样例(成功,摘录,run 20261130_131625,源 runs/20261130_131625/artifacts/20261130_131625_data_join.json):

```json
{
  "run_id": "20261130_131625",
  "step": "data_join",
  "tool": "tools/data_join.py",
  "status": "success",
  "params": {"data.x_join_x_keys": ["ds", "id_number", "mobile", "test_id"], "data.y_join_x_keys": ["ds", "id_number", "mobile"], "data.target_col": "mob3_dpd30", "data.split_col": 202601, "data.month_col": "month", "precheck": false},
  "results": {
    "phase": "joined",
    "out": "runs/20261130_131625/data/20261130_131625_joined.parquet",
    "n_rows": 1498997,
    "joins": [
      {"file_key": "data_X1_指标入模+同盾外_score_1499997", "n_x": 1499997, "n_unmatched": 1000, "match_rate": 0.999333, "n_base_before": 1498997, "n_base_after": 1498997}
    ],
    "target_distribution": {"1": 749895, "0": 749102},
    "split_counts": {"base_data": 1097199, "test_data": 401798},
    "month_counts": {"202603": 145595, "202602": 132402},
    "bad_rate": 0.500265
  },
  "summary": {"n_rows": 1498997, "match_rates": {"data_X1_指标入模+同盾外_score_1499997": 0.999333}}
}
```

注:month_counts 原长 12(202505~202604)留前 2;results 另含 n_y/join_keys 未摘录;该历史 run 的 results.clean_summary 按现行口径由拼表前清洗(pre_join_clean)artifact 承载;out 为 .parquet 系该 run 当时口径,现行统一 .csv(见 L1 表 1),样例仅示范信封结构。X-X 匹配率 99.9333%,1000 行未匹配(占 0.0667%),Y 基表全匹配;差异已提示用户判断。

- 真实样例(失败,摘录,同 run 修复前一次执行;ds 整型日期 epoch 误读 bug 已修复并合并 main,原失败信封被重跑覆盖,此摘录留档;哈希脱敏):

```json
{
  "run_id": "20261130_131625",
  "step": "data_join",
  "tool": "tools/data_join.py",
  "status": "invalid_data",
  "results": {},
  "summary": {},
  "error": {
    "code": "invalid_data",
    "message": "data_X(data_X1_指标入模) 连接键存在重复(重复匹配),示例: [{'ds': '19700101', 'id_number': '<脱敏>', 'mobile': '<脱敏>'}, {'ds': '19700101', 'id_number': '<脱敏>', 'mobile': '<脱敏>'}]",
    "hint": "去重或修正连接键后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)"
  }
}
```

注:示例原长 5 留 2;ds='19700101' 即 epoch 误读证据(整型 20260225 被按纳秒时间戳解析),修复后按 %Y%m%d 显式解析。error.code 原落库值为数字 4,协议已统一字符串语义码(AGENTS.md 5.3),此处按现行协议改写为 "invalid_data"。

- 禁止项:禁止 Agent 推理 join key 候选;target/month/feature/exclude 角色列作键报错;复合键不做字符串拼接;不设硬阈值;连接后不再触碰原始文件

### 5. 缺失单一值统计(missing_single_stats)

- 步骤名:缺失单一值统计(missing_single_stats);统计 Agent;tools/missing_single.py
- 输入:建模宽表 runs/{run_id}/data/{run_id}_joined.csv;config(feature_cols 等)
- 处理:逐指标缺失率=空值数/总样本数;单一值率=非空中最高频取值占比;全空列单一值率规定为 1
- 输出:{run_id}_missing_single_stats.json,每指标 {file_name, feature, missing_rate, single_value_rate}
- 失败:通用协议;缺参 → error(missing_param/invalid_param);工具/依赖缺失 → tool_missing
- 真实样例:未执行,无真实样例
- 禁止项:只计算统计量并落库,不产出 kept/reason、不做筛选判定;公式只在 tools/ 内实现

### 6. IV衰减率统计(iv_decay_stats)

- 步骤名:IV衰减率统计(iv_decay_stats);统计 Agent;tools/iv_calc.py
- 输入:建模宽表;config binning.iv_init_bins(默认 100)/iv_max_bins(默认 6)
- 处理:分箱边界仅在基准群体 train+test 非空样本上确定——等频 iv_init_bins 箱→卡方合并至 iv_max_bins 箱;同一套边界套用全量/train+test/oot;空值单独 missing 箱参与 IV 计算且始终呈现;WOE_i=ln((bad_i/Bad)/(good_i/Good)),IV=Σ(bad_i/Bad−good_i/Good)×WOE_i,占比 1e-6 平滑;三口径 iv_total/iv_train_test/iv_oot;iv_decay_rate=(iv_oot−iv_train_test)/iv_train_test,iv_train_test≈0 置 null 并预警
- 输出:{run_id}_iv_decay_stats.json,每指标 {file_name, feature, iv_total, iv_train_test, iv_oot, iv_decay_rate, bins:[{bin, range, total, bad, good, woe, iv_part}]}
- 失败:通用协议;划分口径 train/test/oot 映射见 AGENT/stats_agent.md「划分口径」
- 真实样例:未执行,无真实样例
- 禁止项:missing 箱不参与卡方合并;分箱参数不得硬编码;不做筛选判定;统计口径(基准 train+test,对比 oot)与建模口径相互独立不共通

### 7. PSI统计(psi_stats)

- 步骤名:PSI统计(psi_stats);统计 Agent;tools/psi_calc.py
- 输入:建模宽表;config binning.psi_bins(默认 10)
- 处理:等频 psi_bins 箱,分位点以基准(expected)群体切分,逐对比较各自在基准群体上独立切分;空值独立 missing 箱参与;PSI=Σ 占比差×ln(a_i%/e_i%),1e-6 平滑;四项——psi_train_test_vs_oot(基准 train+test 对比 oot)、psi_adjacent_month(每月 vs 前一月,取序列最大)、psi_vs_first_month(每月 vs 首月,取最大)、psi_vs_last_month(每月 vs 末月,取最大)
- 输出:{run_id}_psi_stats.json,每指标 {file_name, feature, psi_train_test_vs_oot, psi_adjacent_month_max, psi_vs_first_month_max, psi_vs_last_month_max, 月度明细};四个主字段与 screen_rules 的 stat 名一一对应
- 失败:通用协议;单月/oot 空集等边界按测试方案约定处理
- 真实样例:未执行,无真实样例
- 禁止项:分位点不得以对比群体切分;不做筛选判定;阈值不得硬编码

### 8. 统计量宽表合并(stat_wide_merge)

- 步骤名:统计量宽表合并(stat_wide_merge);统计 Agent;tools/stat_merge.py(第一次调用)
- 输入:missing_single_stats、iv_decay_stats、psi_stats 三个 artifact(按英文名检索)
- 处理:按 file_name + 指标名 merge 为一张「指标×统计量」宽表(DataFrame)
- 输出:runs/{run_id}/data/{run_id}_stat_wide.csv + {run_id}_stat_wide_merge.json;results 含宽表路径、行数、统计量列清单,预留筛选瀑布表字段供 fst_var_select 写回
- 失败:通用协议;工具未实现(目录树有列,tools/ 下无 stat_merge.py)→ 执行前检查落 tool_missing,停止提示用户
- 真实样例:未执行,无真实样例
- 禁止项:只合并不判定;缺工具严禁现场编写替代合并代码

### 9. 规则初筛(fst_var_select)

- 步骤名:规则初筛(fst_var_select);筛选 Agent;tools/fst_var_select.py;不新增 artifact
- 前置分析:执行前分析 Agent 调 tools/fst_var_select.py --analyze 产 {run_id}_analysis_fst_var_select.json(IV/PSI 分位分箱表,results.user_confirmed=false);决策点:用户确认阈值写回 user_confirmed=true 后筛选 Agent 才执行本步(口径见 AGENT/analysis_agent.md「初筛前置分析」)
- 输入:config screen_rules;统计宽表 runs/{run_id}/data/{run_id}_stat_wide.csv
- 处理:逐规则三要素(stat/op/value)判定,满足保留条件通过,不满足按级别 exclude 剔除/warn 预警;只评估宽表已合并统计量对应的规则;「psi_*」通配行对四项 PSI 生效;gain_ratio 规则受 screen_options.drop_low_importance 开关控制(默认 false,开启时仅在 final_var_select 执行);统计量 null 跳过判定标记预警;输出瀑布表 {rule, dropped_count, remaining_count, cumulative_dropped_ratio}
- 输出:kept/reason 写回宽表 csv;瀑布表写入 stat_wide_merge 信封 results;初筛存活指标进入 correlation_cluster 与 pre_model_importance
- 失败:通用协议;工具未实现(tools/ 下无 fst_var_select.py)→ tool_missing
- 真实样例:未执行,无真实样例
- 禁止项:禁止在工具或提示词中写死阈值,一律解析 config;null 不剔除不报错;不新增 artifact;统计 Agent 不得代做筛选

### 10. 相关性聚簇(correlation_cluster)

- 步骤名:相关性聚簇(correlation_cluster);统计 Agent;tools/correlation.py
- 输入:建模宽表;规则初筛(fst_var_select)存活指标(读宽表 kept);config corr.corr_cluster_r(默认 0.8)
- 处理:存活指标两两皮尔森系数(成对完整观测),|r|>corr_cluster_r 用并查集归簇
- 输出:{run_id}_correlation_cluster.json,相关矩阵摘要 + 簇列表
- 失败:通用协议
- 真实样例:未执行,无真实样例
- 禁止项:仅初筛存活指标;不直接剔除(供 final_var_select 决策);不做筛选判定

### 11. 预模型重要度(pre_model_importance)

- 步骤名:预模型重要度(pre_model_importance);统计 Agent;tools/lgbm_importance.py
- 输入:建模宽表(全量,含 oot 行);初筛存活指标;config lgbm.kfold(n_splits=5/seed=42/early_stopping_rounds=10)+ lgbm.pre_model_params(固定默认参数,含 seed 与 deterministic 保证可复现)
- 处理(裁决 2026-12-07,推翻 12-03「base 单次训练+oot 验证」):全量宽表 KFold(n_splits, shuffle=True, random_state=seed),每折训练折训练、验证折早停,num_iterations 作轮数上限;gain 为 K 折求和,gain_ratio=单指标汇总 gain/全特征汇总 gain,rank 按汇总 gain 降序(并列按存活顺序);gain_pos_folds=gain>0 的折数,fold_inclusion_rate=gain_pos_folds/n_splits;全体存活指标都出行,未被分裂使用的 gain=0;cv_auc/cv_ks=每折验证折 AUC/KS 均值(单类折跳过,全部折无效→null+warning)
- 输出:{run_id}_pre_model_importance.json,{feature, gain, gain_ratio, rank, gain_pos_folds, fold_inclusion_rate} + cv_auc/cv_ks 参考;summary={features, cv_auc, cv_ks}
- 失败:通用协议;依赖缺失(如 lightgbm)→ tool_missing,提示安装命令;样本数<n_splits → invalid_data;总 gain=0 → gain_ratio 全 0、rank 按存活顺序正常落库
- 真实样例:未执行,无真实样例
- 禁止项:仅初筛存活指标;不寻参;缺失值 lightgbm 原生处理不填充;不做筛选判定

### 12. 统计量宽表补齐(stat_wide_complete)

- 步骤名:统计量宽表补齐(stat_wide_complete);统计 Agent;tools/stat_merge.py(第二次调用)
- 输入:统计宽表;correlation_cluster、pre_model_importance artifact
- 处理:簇号 cluster_id、gain/gain_ratio/rank/gain_pos_folds/fold_inclusion_rate 并入宽表;被 fst_var_select 剔除指标对应字段填 null
- 输出:更新 runs/{run_id}/data/{run_id}_stat_wide.csv + {run_id}_stat_wide_complete.json;补齐后完整统计宽表是 final_var_select 直接上游
- 失败:通用协议;工具未实现(stat_merge.py 缺失)→ tool_missing
- 真实样例:未执行,无真实样例
- 禁止项:只补齐不判定;缺工具严禁现场编写替代代码

### 13. 指标终筛(final_var_select)

- 步骤名:指标终筛(final_var_select);筛选 Agent(用户确认);tools/final_var_select.py
- 输入:完整统计宽表(stat_wide_complete 产出);config screen_rules/screen_options/corr.cluster_representative
- 处理:综合 IV、衰减率、PSI、重要度、簇内代表(默认 "iv" 簇内保留 IV 最高,可配 "importance");drop_low_importance=true 时执行 gain_ratio 规则剔除;输出保留/剔除全清单与逐条理由;决策点呈现清单,用户确认或手工增删后写回 config 覆盖项再落库
- 输出:{run_id}_final_var_select.json,results={selected:[...], dropped:[{feature, reason}], user_confirmed};decisions 形状 {selected, dropped}
- 失败:通用协议;user_confirmed=false 主 Agent 停止调度等确认,禁止代填
- 真实样例:未执行,无真实样例
- 禁止项:阈值不得硬编码;未经用户确认不得进入下游;每条判定须附规则依据(stat/op/value/级别)

### 14. 贝叶斯寻参(bayes_search)

- 步骤名:贝叶斯寻参(bayes_search);建模 Agent;tools/bayes_search.py
- 输入:final_var_select selected 指标;config search(n_trials 默认 100、objective 默认 0.5*test_auc+0.5*test_ks、auc_gap_max 默认 0.05、TPE_seed 默认 42、num_boost_round 默认 200、early_stopping_rounds 默认 10、lift_points 默认 [0.01,0.05,0.1,0.9,0.95,0.99]、search_space 含必需维度 random_state)、data.model_split.test_size(默认 0.3)、binning.psi_bins/eval_bins、score(expn/intv/eps)、shape_rules
- 处理:Optuna TPE(sampler 种子 TPE_seed,与 random_state 不联动);base_data 行 train_test_split(test_size, random_state=trial 采样值)→train/test,test_data→oot 仅报告;random_state 同值两用:划分种子+该 trial LightGBM seed;lgb.train 以 test 早停,best_iteration 预测概率转 score 算指标(score 口径与分布形态/排序性判断见 AGENT/modeling_agent.md「score 口径」);|train_auc−test_auc|>auc_gap_max 判过拟合,该 trial 目标值减 1.0
- 输出:{run_id}_bayes_search.json,results={features, best_params, trials(全部 n_trials 行扁平 dict:trial_id+参数列+importance_features+n_trees+{train,test,oot}_ks/_auc+LIFT 18 列+psi_train_test/psi_train_oot/psi_test_oot+{train,test,oot}_shape/_rank 6 判断列+objective_value+overfit,目标值降序;KS/AUC/LIFT/PSI 统一在 score 上算,分箱/分布明细表不入信封), study{n_trials, objective, TPE_seed, best_trial_id, best_value}, warning?}
- 失败:通用协议;依赖缺失(optuna/lightgbm)→ tool_missing 提示安装命令
- 真实样例:未执行,无真实样例
- 禁止项:oot 不得参与寻参;目标函数/约束/搜索空间不得硬编码;划分口径见 AGENT/modeling_agent.md「划分口径」,与统计口径不共通;测试场景固定 TPE_seed 与超参保证复现(L3)

### 15. SHAP贡献分析(shap_contrib_analysis)

- 步骤名:SHAP贡献分析(shap_contrib_analysis);建模 Agent;tools/shap_contrib.py
- 输入:bayes_search 信封 trials;建模宽表 runs/{run_id}/data/{run_id}_joined.csv;config params_sort_rules/shap_top_n(默认 20),重训与指标口径同 bayes_search(search/data.model_split/score/binning)
- 处理:复用 rank_trials(status 前置同超参挑选)排序取 TOP shap_top_n;逐 trial 按 bayes_search 同口径重训(random_state=trial 值、test 早停、best_iteration);booster.predict(pred_contrib=True) 精确 TreeSHAP 算 test/oot 两群体贡献漂移:share=群体内 mean_abs_shap 占比,share_delta=|share_oot−share_test|∈[0,1];逐 trial drift_table+摘要 3 列(shap_max_drift_ratio/shap_max_drift_feature/shap_mean_share_delta),cross_trial 逐特征汇总按 mean_share_delta 降序;LLM 读漂移表产文本调整建议落 llm_advice(AGENTS.md 3.1 例外二,固定标注「仅参考建议，不构成决策」);口径见 AGENT/modeling_agent.md「SHAP贡献分析」
- 输出:{run_id}_shap_contrib_analysis.json,results={shap_top_n, sort_rules, trials, cross_trial, llm_advice, warning?};summary={n_trials_analyzed, top_drift_feature, max_share_delta}
- 失败:通用协议;排序 metric 缺失/null → business_error;oot 空集/单类 → 漂移字段与 llm_advice 置 null+warning 正常落库
- 真实样例:未执行,无真实样例
- 禁止项:数值必须出自 tools/,LLM 禁止推理产出漂移数值;重训口径不得偏离 bayes_search;无决策点,建议不构成决策

### 16. 超参挑选(hyperparam_choose)

- 步骤名:超参挑选(hyperparam_choose);建模 Agent(用户确认);无计算,纯抽取呈现
- 输入:bayes_search 信封 trials + shap_contrib_analysis 信封(webui 确认卡读此两信封,非自身)
- 处理:rank_trials(status 前置 Success 组前/Fail 组后,组内 params_sort_rules 加权,overfit→Fail 否则 Success)排序取 TOP top_n_trials;candidates=trials 全列+status+SHAP 漂移摘要 3 列(按 trial_id 纯抽取 shap 信封,TOP shap_top_n 之外置 null);呈现多张结构化对比表(核心指标表:参数组×三群体 AUC/KS×train-test gap×分布形态/排序性 6 判断列×objective_value/overfit;LIFT 表 18 列;PSI 表 3 列),零计算不出推荐理由;决策点用户挑选(默认 chosen=排序第 1 名)
- 输出:{run_id}_hyperparam_choose.json,{candidates, sort_rules, chosen_params, chosen_by:"user", trial_id, user_confirmed};decisions 形状 {trial_id, chosen_params}
- 失败:通用协议;user_confirmed=false 停止等确认
- 真实样例:未执行,无真实样例
- 禁止项:无计算;不替用户做超参决定;不出推荐理由;排序逻辑不消费 shap 列

### 17. 正式建模评估(model_train_eval)

- 步骤名:正式建模评估(model_train_eval);建模 Agent;tools/model_train.py
- 输入:final_var_select selected 指标;hyperparam_choose chosen_params(必含 random_state);stat_wide_merge 信封 → 统计量宽表(common.stats_io.load_stat_wide,入模变量信息纯抽取用);config search.num_boost_round/early_stopping_rounds/lift_points、data.model_split.test_size、data.month_col、binning.eval_bins/psi_bins/dist_plot_bins(默认 20,分布图直方图箱数)、score、shape_rules
- 处理:训练口径与 bayes_search 完全一致(base_data 行 train_test_split(random_state=chosen_params 值)划 train/test、test 早停、best_iteration 预测概率转 score,oot 仅报告);训练后 booster.save_model 落 runs/{run_id}/models/{run_id}_model.txt(num_iteration=best_iteration),信封登记 model_path 交 model_save 登记保存校验;评估指标对齐 bayes_search trials 行口径(importance_features/n_trees/三群体 KS/AUC/LIFT 18 列/PSI 3 列/shape/rank 6 判断列,统一在 score 上算,见 AGENT/modeling_agent.md「score 口径」);bin_tables{train,test,oot} 等频 eval_bins 箱表(箱、区间、样本、坏数、坏率、累计占比、lift);distribution_stats(三群体分位数/跨度/偏度/堆积占比/shape 与 rank 标签);score_psi(base 全体分数 vs oot,等频 psi_bins);模型效果表(裁决 2026-12-07):effect_overall=test+oot 合并群体(oot 空→退化 test),effect_monthly=全量 train+test+oot 按 data.month_col 分组(Total 行+逐月行 month 升序),字段 total/bad/bad_rate/ks/auc/lift_*(分位点复用 search.lift_points,单尾 k 口径),单一类别群体/月 KS/AUC/LIFT 置 null;score_psi_monthly(裁决 2026-12-07 二轮):全量行按 month 分组,adjacent_month 上一月为 base/vs_first_month 首月为 base/vs_last_month 末月为 base,等频 psi_bins 定边界,{month,psi} 序列,单月→三序列空;score_dist_plots(裁决 2026-12-07 二轮):{train,test,oot} 各 {edges,counts,kde_x,kde_y},等宽 dist_plot_bins 直方图+gaussian_kde 100 点网格缩放至 counts 量纲,score 单一唯一值→kde 置 null;feature_info(裁决 2026-12-07 二轮):读统计量宽表按 features 取行,gain=最终模型 gain(非宽表 gain),rank=gain 降序名次并列按 features 顺序,行按 rank 升序,其余字段纯抽取 null 透传,特征行缺失→invalid_data
- 输出:{run_id}_model_train_eval.json,{chosen_params, features, metrics, model_path, bin_tables, distribution_stats, score_psi, effect_overall, effect_monthly, score_psi_monthly, score_dist_plots, feature_info, warning?} + 模型文件 runs/{run_id}/models/{run_id}_model.txt;summary={oot_auc, oot_ks, score_psi, oot_rows}
- 失败:通用协议;oot 空集/单类 → oot 指标、含 oot 的 PSI、bin_tables.oot、distribution_stats.oot、score_psi、score_dist_plots.oot 置 null+warning 正常落库;month 列缺失 → invalid_data
- 真实样例:未执行,无真实样例
- 禁止项:oot 不得参与训练/早停;评估指标只能由 tools/ 计算;划分口径见建模 Agent「划分口径」

### 18. 模型保存(model_save)

- 步骤名:模型保存(model_save);建模 Agent;tools/model_save.py
- 输入:model_train_eval 信封 model_path;final_var_select selected
- 处理:模型登记保存校验——模型文件由 model_train_eval 训练后落盘,本步不重复保存;校验文件存在 + lgb.Booster 可加载 + 特征名与 final_var_select selected 一致
- 输出:{run_id}_model_save.json,{model_path, summary};本步零 config 键
- 失败:通用协议;任一校验失败 → business_error,hint 提示重跑 model_train_eval
- 真实样例:未执行,无真实样例
- 禁止项:模型文件不入 git(runs/ 在 .gitignore)

### 19. 最终报告(final_report)

- 步骤名:最终报告(final_report);分析 Agent;tools/final_report.py
- 输入:model_train_eval 信封(按英文名检索)
- 处理:6 sheet 固定顺序(裁决 2026-12-07 二轮):参数与特征(chosen_params 两列表+features 清单)/模型效果(纯表两模块无图:effect_overall 单行表+effect_monthly Total 行+逐月行)/模型稳定性(PSI 3 行表+柱状图保留;score_psi_monthly 三月度明细表 adjacent_month/vs_first_month/vs_last_month,无新增图;原 PSI sheet 更名,原 score_psi sheet 删除)/分箱排序(bin_tables 三群体堆叠+bad_rate 折线图)/分布统计(distribution_stats 三群体表+spread 柱状图;score_dist_plots 三张直方图+kde 趋势线组合图,oot null 跳过)/入模变量信息(feature_info 纯表 rank 升序,无图);每 sheet 末行数据下一行写口径注释;全 sheet 零计算纯抽取 model_train_eval 信封;LLM 解读=临时分析(用户请求驱动,可新建 tools/ 函数承载计算,数值仍出自 tools/,结论不落库,固定标注「仅临时分析，结论仅作参考」,AGENTS.md 3.1 例外)
- 输出:{run_id}_final_report.json,results={xlsx_path, sheets, source_artifacts} + runs/{run_id}/reports/{run_id}_final_report.xlsx;区别于分析文件 {run_id}_analysis_<步骤英文名>.json(后者不入 WORKFLOW、不作任何步骤数据输入依赖)
- 失败:通用协议;依赖缺失(xlsxwriter)→ tool_missing 提示安装命令
- 真实样例:未执行,无真实样例
- 禁止项:禁止凭空捏造和假设;数值只能由 tools/ 计算;临时分析结论禁止落库

***

## 附:样例 run 状态摘要(20261130_131625)

- 已完成:data_peek、column_role_infer(已确认)、pre_join_clean(重跑成功)、data_join(重跑成功);宽表 1498997 行 × 32 列,month 202505~202604
- 待用户关注:X-X 匹配率 99.9333%(1000 行未匹配,占 0.0667%);默认 clean_rules 未命中任何列,-999 等特殊值未清洗,需客户输入匹配实际列名的规则
- 未执行:missing_single_stats 起全部下游步骤;其中 stat_wide_merge/fst_var_select/stat_wide_complete/model_save 对应工具未实现
- 旧编号文件 20261122_195550_01_peek.json 违反命名协议(禁止编号),不作为样例,待清理
"""


def build():
    agents_md = read_text("AGENTS.md")
    proj_md = read_text("项目文档.md")

    registry = "\n".join(extract_table(agents_md, ["中文名", "英文名", "执行 Agent", "产物形态"]))
    common_tools = "\n".join(extract_table(agents_md, ["中文名", "英文名", "脚本", "产物形态"]))
    red_lines = [l for l in extract_section(agents_md, "3. 绝对不可违反的规则", "4. 工具调用协议")
                 if l.strip().startswith("- 3.") or l.strip().startswith("- 例外")]
    goal = first_line_starting(proj_md, "1. 目标:")
    arch = "\n".join(extract_section(
        proj_md, "1. 执行架构(目标与非目标、角色拓扑、调用链的事实源):",
        "2. WORKFLOW(全流程顺序事实源):"))
    workflow = "\n".join(extract_table(proj_md, ["步骤", "执行 Agent", "输入", "操作", "输出"]))
    tree = "\n".join(extract_fenced(proj_md, "4. 目录结构"))

    header = HEADER.format(now=datetime.now().astimezone().isoformat(timespec="seconds"),
                           commit=git_commit())

    l0 = (
        "## L0 意图页\n\n"
        "【目标】(照录 项目文档.md【1】1)\n\n"
        f"{goal}\n\n"
        "【执行架构与边界】(照录 项目文档.md【2】1,含非目标)\n\n"
        f"{arch}\n\n"
        "【红线】(照录 AGENTS.md 3.1-3.7,恰 7 条)\n\n"
        + "\n".join(red_lines)
    )

    l1 = (
        "## L1 事实表(照录)\n\n"
        "### 表 1 命名注册表(照录 AGENTS.md 2.4,19 步)\n\n"
        f"{registry}\n\n"
        "> 「执行 Agent」列与 项目文档.md WORKFLOW 同源,改则同改。\n\n"
        "通用工具(照录 AGENTS.md 2.5,不入 WORKFLOW、不作任何步骤上游依赖):\n\n"
        f"{common_tools}\n\n"
        "### 表 2 WORKFLOW(照录项目文档.md【2】2,19 行,顺序即执行顺序)\n\n"
        f"{workflow}\n\n"
        "> 「执行 Agent」列与 AGENTS.md 2.4 注册表同源,改则同改。\n\n"
        "### 表 3 目录树(照录项目文档.md【2】4)\n\n"
        "```\n"
        f"{tree}\n"
        "```\n\n"
        f"{IMPLEMENT_STATE}"
    )

    parts = [header, "***", l0, "***", l1, "***", L2_TEMPLATE]
    OUT.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    print(f"已生成 {OUT}(源 commit:{git_commit()})")


if __name__ == "__main__":
    build()
