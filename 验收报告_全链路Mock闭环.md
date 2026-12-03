# 全链路 Mock 闭环验收报告

- 验收日期:2026-12-03
- 验收基线:feature/mock-loop(T1-T6,提交 cc05c47…d0aa07e),squash merge f96a6ee 已推 main2-min_finish;重构前备份 tag V2.15
- 验收范围:第四步「全链路 Mock 闭环」——mock_mode 路由、合成数据生成器、18 步 mock、三决策步接线、调度层状态机
- 验收方法:pytest 门禁(13 项)+ /tmp 沙箱冒烟两轮(success 路径一轮、非 success 补验一轮);冒烟脚本与沙箱用完即删,仓库零污染
- 数据红线:全程合成数据(1000 行、固定 seed 42、6 月份),符合 AGENTS.md 8.2

## 一、结论

**通过。** success 路径端到端跑通;非 success 状态(error/tool_missing/invalid_data)与调度状态(paused/stopped/done)、失败信封协议、重试/超时机制、失败后断点恢复均已验收,无遗留失败项。

此前 pytest 已覆盖部分非 success(协议退出 2/3 不重试、异常重试耗尽、超时、真实 stub tool_missing、stopped);本轮补验 mock 闭环内 9 个非 success 场景,9/9 PASS。

## 二、success 路径验收

### 2.1 L2 集成测试(tests/test_l2_workflow.py,pytest 沙箱)

| 断言项 | 结果 |
|---|---|
| WORKFLOW 18 步全执行,artifact 17 个(规则初筛 rule_screen 无自身信封,AGENTS.md 2.4) | PASS |
| 信封 schema 八字段齐全(run_id/step/tool/timestamp/params/status/results/summary),run_id/step 与文件名一致 | PASS |
| 特征数单调不增:宽表连接 12 → 规则初筛 7 → 指标终筛 6 | PASS |
| 三决策步 paused → 模拟确认 → 推进,最终 done | PASS |
| models/{run_id}_model.txt 存在;model_train_eval oot 分箱表非空;final_report 汇总 16 步 | PASS |
| 全程零失败信封 | PASS |

### 2.2 沙箱冒烟(run_id=20261203_164943)

| 阶段 | 关键结果 |
|---|---|
| 数据窥探(data_peek) | 3 文件逐个 success |
| 列角色推断(column_role_infer) | paused,12 指标列;确认+写映射/连接键后恢复 |
| 拼表前清洗(pre_join_clean) | 3 文件,特殊值转 nan 174 处 |
| 宽表连接(data_join) | 1000 行,12 特征,base_data 664 / test_data 336 |
| 统计链(缺失单一值/IV衰减/PSI/宽表合并) | 12 特征,6 月份,10 统计列 |
| 规则初筛(rule_screen) | 12 → 7,瀑布表写入 stat_wide_merge 信封 |
| 相关性聚簇(correlation_cluster) | 7 指标 6 簇 |
| 预模型重要度(pre_model_importance) | oot_auc 0.78 / oot_ks 0.45 |
| 统计量宽表补齐(stat_wide_complete) | 被剔 5 指标填 null |
| 指标终筛(var_select) | paused,保留 f0_01/f0_02/f0_04/score_01/score_02/score_03 |
| 贝叶斯寻参(bayes_search) | 100 trials,best trial 94,best_value 0.630024 |
| 超参挑选(hyperparam_choose) | paused,trial 94,test_auc 0.785133 / test_ks 0.474915 |
| 正式建模评估(model_train_eval) | oot_auc 0.78 / oot_ks 0.45 / score_psi 0.030783 / oot_rows 509 |
| 模型保存(model_save)+最终报告(final_report) | 模型文件落库;报告 16 步;state=done |

## 三、非 success 状态验收矩阵

### 3.1 本轮沙箱补验(9/9 PASS)

| 编号 | 场景 | 期望协议 | 实测 | 结果 |
|---|---|---|---|---|
| S1 | data_peek 缺 input | Agent 拦截(4.5):error/missing_param/exit 2,信封落 errors/ | exit=2,code=missing_param,results 置空 | PASS |
| S2 | 统计步上游 artifact 缺失 | error/business_error/exit 2,hint 指引先跑上游 | exit=2,hint=「先执行上游步骤 data_join 后再重跑本步」 | PASS |
| S3 | column_role_infer 缺 data_y | scheduler stopped,error/missing_param/exit 2 | state=stopped,exit=2 | PASS |
| S4 | 角色卡未确认直调清洗 | error/exit 2,「列角色未确认,禁止清洗」 | exit=2,拦截生效 | PASS |
| S5 | S4 失败后确认后重推 | 断点恢复,越过失败步继续 | state=paused,step=var_select | PASS |
| S6 | data_join 缺 y_join_x_keys | stopped/error/exit 2 | state=stopped,exit=2 | PASS |
| S7 | 标签列非 0/1 | stopped/invalid_data/exit 4,信封落 errors/ | status=invalid_data,exit=4,code=invalid_data | PASS |
| S8 | S7 修复数据后重推 | 断点恢复继续 | state=paused,step=var_select | PASS |
| S9 | 失败信封协议 5.3 | errors/ 信封 results 置空、error{code,message,hint} 齐全;artifacts/ 只允许 success | 5 个失败信封全合规 | PASS |

说明:失败步恢复成功后,artifacts/ 与 errors/ 同名信封并存属合法历史痕迹(协议 5.3 只要求失败信封不落 artifacts/)。

### 3.2 pytest 既有覆盖(tests/test_tool_runner.py、tests/test_scheduler.py)

| 场景 | 期望协议 | 测试项 | 结果 |
|---|---|---|---|
| exit 2/3 协议退出 | 不重试,原样返回,各执行 1 次 | test_protocol_exit_not_retried | PASS |
| 恒 exit 1 异常退出 | 重试耗尽(max_retries=1 → 共 2 次),落 errors/ 信封 unknown_error,返回 exit 2 | test_abnormal_exit_retries_exhausted | PASS |
| 工具超时 | 视同异常退出参与重试,耗尽落信封(message 含「超时」) | test_timeout_counts_as_abnormal | PASS |
| 真实 stub 未实现(mock_mode=false) | stopped/tool_missing/exit 3,error.hint 供 LLM 解读 | test_advance_stops_at_stub | PASS |
| 决策步未确认 | locate/advance 返回 paused,不执行任何步骤 | test_decision_pause_and_resume、test_advance_paused_no_execution | PASS |
| rule_screen 完成判定 | stat_wide_merge 信封含 waterfall 即已完成 | test_rule_screen_special_case | PASS |
| 18 步全完成 | locate 返回 done | test_locate_all_done | PASS |
| 入口一致性 | main.py 与 scheduler 共用 advance/WORKFLOW 同一对象 | test_entry_uses_same_state_machine | PASS |

### 3.3 状态与退出码覆盖汇总

| status | 退出码 | 覆盖来源 |
|---|---|---|
| success | 0 | L2 + 冒烟 + test_success_status_line |
| error(missing_param) | 2 | S1、S3 |
| error(business_error) | 2 | S2、S4、S6 |
| error(unknown_error,重试耗尽/超时) | 2 | test_tool_runner 两项 |
| tool_missing | 3 | test_advance_stops_at_stub、test_protocol_exit_not_retried |
| invalid_data | 4 | S7 |
| 调度状态 paused/stopped/done | — | L2、S3/S6/S7、test_scheduler |

## 四、门禁与环境卫生

- pytest tests/ -q:13 passed(feature 分支与 main2-min_finish 各跑一遍)
- 冒烟均在 /tmp 临时沙箱 cwd 执行,脚本与沙箱已删除;仓库工作区干净
- 真实工具 stub 零改动,mock 仅同名镜像 + Agent mock_mode 接线

## 五、边界与遗留

- 本报告仅验收 Mock 闭环;真实工具实现未落地,不在本次范围
- L3 复现性测试(同配置重跑 best_params/预测逐位一致)未执行,属后续迭代
- 非 success 补验为临时冒烟,未沉淀为 pytest 用例;如需固化为回归门禁,另行批准后再写