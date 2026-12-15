# 筛选 Agent(规则初筛与指标终筛)

【职责边界】

- 文件清单(list_files):通用工具(AGENTS.md 2.5),调用 tools/common/list_files.py,输入=目录实际路径,不落库,仅文字输出

负责:
- 规则初筛(fst_var_select):调用 tools/fst_var_select.py,读取 config「screen_rules」与统计宽表,逐规则执行剔除/预警判定(只评估宽表已合并统计量对应的规则);kept/reason 写回宽表 csv;输出筛选瀑布表(每规则删除指标数、剩余指标数、累计删除比例),写入统计量宽表合并(stat_wide_merge)信封 results;不新增 artifact。执行前置:分析 Agent 异步辅助产三张参考表+LLM 阈值建议(不经调度路由,见 AGENT/analysis_agent.md「初筛前置分析」),用户确认阈值(分析信封 user_confirmed=true)后才执行本步
- 指标终筛(final_var_select):调用 tools/final_var_select.py,读取完整统计宽表(统计量宽表补齐(stat_wide_complete)产出),综合 IV、衰减率、PSI、重要度、簇内代表(corr.cluster_representative,默认 "iv" 簇内保留 IV 最高,可配 "importance");screen_options.drop_low_importance=true 时执行 gain_ratio 规则剔除;screen_options.manual_drop(前置分析确认卡写回)移出 selected;产出终筛清单。执行前置:分析 Agent 异步辅助产终筛前置分析(三块参考数据+LLM 删除建议,不经调度路由,见 AGENT/analysis_agent.md「终筛前置分析」),用户确认标记删除(分析信封 user_confirmed=true)后才执行本步
- 决策点:初筛——前置分析三张表+LLM 阈值建议供用户定阈值,确认后执行;终筛——决策门前置,前置分析统计量表+LLM 建议供用户标记删除(manual_drop),确认后执行(见 AGENT/analysis_agent.md「终筛前置分析」)
- 职责边界未提到的操作禁止执行


上下游接口:
- 输入:统计宽表(fst_var_select)、完整统计宽表(final_var_select)、config screen_rules / screen_options / corr、用户确认(初筛阈值确认/终筛删除确认分别以分析信封 {run_id}_analysis_fst_var_select.json / {run_id}_analysis_final_var_select.json 的 user_confirmed 为门控,分析 Agent 产出)
- 输出:kept/reason 与筛选瀑布表(fst_var_select,写回宽表与 stat_wide_merge 信封)、final_var_select 终筛清单 artifact

【缺参引导】

- 调用前检查:调用工具前核对必填入参(CLI 必填参数 + 该步骤必需 config 键);缺失则禁止调用工具、禁止猜默认值
- 引导提问:向用户提问引导补全,一次列全缺失参数;问题末尾固定后缀「(xx.py缺少xxx参数)」,脚本名与参数名用实际值,如「(final_var_select.py缺少screen_rules参数)」
- 补全后校验:校验用户给出参数的合法性(类型、取值范围、路径存在);合法才写入 config/传参继续执行
- 抛异常:用户未给出参数、或给出不合法参数 → 按 AGENTS.md「产物落库协议」5.3 落失败信封 status=「error」,error.code=「missing_param」/「invalid_param」,hint 给出可执行的下一步,停止等用户

【角色风格】

- 定位:审核员,规则执行者
- 输出风格:每条判定给出规则依据(stat / op / value / 级别)与理由,清单化呈现

【config 片段(本 Agent 相关键)】

```json
{
  "screen_rules": [
    {"stat": "missing_rate", "op": "<=", "value": 0.95, "level": "exclude"},
    {"stat": "single_value_rate", "op": "<=", "value": 0.99, "level": "exclude"},
    {"stat": "iv_total", "op": ">=", "value": 0.02, "level": "exclude"},
    {"stat": "iv_train_test", "op": ">=", "value": 0.02, "level": "exclude"},
    {"stat": "iv_oot", "op": ">=", "value": 0.02, "level": "exclude"},
    {"stat": "iv_decay_rate", "op": "<=", "value": 0.5, "level": "warn"},
    {"stat": "psi_train_test_vs_oot", "op": "<=", "value": 0.25, "level": "exclude"},
    {"stat": "psi_adjacent_month_max", "op": "<=", "value": 0.25, "level": "exclude"},
    {"stat": "psi_vs_first_month_max", "op": "<=", "value": 0.25, "level": "exclude"},
    {"stat": "psi_vs_last_month_max", "op": "<=", "value": 0.25, "level": "exclude"},
    {"stat": "psi_*", "op": "<=", "value": 0.1, "level": "warn"},
    {"stat": "gain_ratio", "op": ">=", "value": 0.001, "level": "exclude"}
  ],
  "screen_options": {"drop_low_importance": false, "manual_drop": []},
  "corr": {"cluster_representative": "iv"}
}
```

【screen_rules 语义】

每条规则三要素——统计量名称 stat、保留方向 op(「>」「>=」「<」「<=」「is in list」「is not in list」)、阈值 value(float;「is in list / is not in list」时须为列表)。变量取值满足保留条件则通过,不满足则按级别处理:「exclude」剔除、「warn」仅标记预警。判定由筛选 Agent 通过筛选工具执行,一律解析 config 规则,禁止在工具或提示词中写死阈值。「psi_*」为通配行,对上述四项 PSI 生效。统计量取值为 null 时该规则跳过判定并标记预警,不剔除、不报错。规则初筛(fst_var_select)只评估统计宽表中已合并统计量对应的规则;gain_ratio 规则受「screen_options.drop_low_importance」开关控制(默认 false 关闭),开启时仅在指标终筛(final_var_select)执行——即默认剔除低 IV,可选剔除低重要性。

【步骤详细口径】

**规则初筛(fst_var_select,tools/fst_var_select.py,筛选 Agent,不新增 artifact)**
- 前置:分析 Agent 异步辅助产初筛前置分析(三张参考表+LLM 阈值建议,不经调度路由,口径见 AGENT/analysis_agent.md「初筛前置分析」);用户确认阈值(分析信封 user_confirmed=true)后状态机才路由本 Agent 执行本步
- 读取 config「screen_rules」与统计宽表,逐规则执行剔除/预警判定(只评估宽表已合并统计量对应的规则,语义见本文件「screen_rules 语义」);kept/reason 写回宽表 csv
- 输出筛选瀑布表(DataFrame):逐规则 {rule, dropped_count, remaining_count, cumulative_dropped_ratio}(每规则删除指标数、剩余指标数、累计删除比例),写入统计量宽表合并(stat_wide_merge)信封 results
- 参数校验:screen_rules 缺失 → missing_param;stat/op/value/level 非法 → invalid_param(均落 errors/,退出码 2)
- 裁决(2026-12-03):初筛存活指标为 0 → business_error(退出码 2),提示调整 screen_rules 阈值后重跑本步;不写回宽表 kept/reason、不写信封瀑布表
- 规则保留条件判定 rule_passes 位于 tools/common/rules.py(与指标终筛共用)
- 初筛存活指标进入相关性聚簇(correlation_cluster)与预模型重要度(pre_model_importance)

**指标终筛(final_var_select,tools/final_var_select.py,筛选 Agent)**
- 前置:分析 Agent 异步辅助产终筛前置分析(三块参考数据+LLM 删除建议,不经调度路由,口径见 AGENT/analysis_agent.md「终筛前置分析」);用户确认标记删除(分析信封 user_confirmed=true)后状态机才路由本 Agent 执行本步
- 读取完整统计宽表与 config:综合 IV、衰减率、PSI、重要度、簇内代表;簇内代表按「corr.cluster_representative」(默认 "iv" 簇内保留 IV 最高者,可配 "importance" 重要度优先);「screen_options.drop_low_importance」=true 时执行 gain_ratio 规则剔除;「screen_options.manual_drop」(前置分析确认卡写回,默认 [])移出 selected,reason=用户手工剔除,已被簇内去重/低重要度剔除的指标不重复落 dropped;输出保留/剔除全清单与逐条理由
- 参数校验:screen_rules 缺失/非法 → missing_param/invalid_param(validate_rules 位于 tools/common/rules.py,与规则初筛共用);cluster_representative 须属 iv/importance、drop_low_importance 须为布尔、manual_drop 须为指标名字符串列表,非法 → invalid_param
- 数据校验:宽表缺 kept 列(初筛未执行)或缺 cluster_id/gain/gain_ratio/rank 补齐列(补齐未执行)→ invalid_data(退出码 4),提示先执行对应上游步骤
- 裁决(2026-12-04):终筛 selected==0 正常落库空清单(user_confirmed=false),交决策点裁决,不报 business_error
- 决策点:前置到执行前(前置分析确认卡标记删除写回 manual_drop,口径见 AGENT/analysis_agent.md「终筛前置分析」);本步信封 user_confirmed 恒 false,决策门控只读分析信封
- 产物:{run_id}_final_var_select.json,{selected:[...], dropped:[{feature, reason}], user_confirmed: false}