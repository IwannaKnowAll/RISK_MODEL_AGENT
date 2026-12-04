# 待办

# 开发优先级总表

1. 梳理完整业务链路,区分确定性节点 / LLM 节点,输出工作流主干图、异常分支图
2. 定义全局标准协议:上下文 schema、状态枚举、trace 规范、节点入出参契约
3. 工作流调度引擎最小版本:执行、状态持久化、重试、超时、断点
4. 全链路 Mock 闭环:所有节点 mock,整条流程可端到端跑通
5. 高价值确定性节点逐个替换 Mock,逐个测试、回归链路
6. 剩余规则型节点落地
7. LLM 节点适配器开发、结构化输出校验、prompt 迭代
8. 链路压测、幂等性、边界 case 验收
9. 用户侧产品功能:工作流编排画布、任务列表、详情页、人工干预入口
10. 运维体系:埋点、监控、告警、日志检索、版本管理

# 裁决记录

## 2026-12-04 score 评估体系裁决(文档轮已落,实现轮待做)

- 三步关系:贝叶斯寻参(bayes_search)计算层 → 超参挑选(hyperparam_choose)展示决策层(零计算) → 正式建模评估(model_train_eval)验证层(落全量明细表) → 最终报告(final_report)打包解读层
- 概率转分数 calc_score:score=int(ln((1−pred)/pred)×expn/ln2−intv),pred 先 clip[eps,1−eps];expn=150、intv=300(用户给定),eps=1e-6(建议值,待确认);两阶段 KS/AUC/LIFT/PSI 统一在 score 上算;口径事实源 AGENT/modeling_agent.md「score 口径」
- trials 新增 {train,test,oot}_shape/_rank 6 判断列,分箱/分布明细表不入寻参信封;shape_rules 默认 q_low=0.1/q_high=0.9/spread_min=50/pile_max=0.05/skew_max=2(用户已认可)
- model_train_eval:oot_bin_table 扩展为 bin_tables{train,test,oot} + distribution_stats,score_psi 保留,summary 不变
- final_report:分 sheet 产 reports/{run_id}_final_report.xlsx(依赖 xlsxwriter);LLM 解读=临时分析,结论不落库,固定标注「仅临时分析，结论仅作参考」;AGENTS.md 3.1 增唯一例外,3.2/6.3 同步引用

# 实现待办(score 评估体系,实现轮执行)

1. 开工前按 AGENTS.md 7.4 完成高危备份(改指标公式/落库协议)
2. 新建 tools/common/score.py(calc_score)、tools/common/eval_tables.py(分箱表/分布统计/判断列)、tools/final_report.py(分 sheet xlsx)
3. 改 tools/bayes_search.py(trials 加 6 判断列、指标转 score 口径)、tools/model_train.py(bin_tables/distribution_stats、指标转 score 口径)
4. 安装 xlsxwriter(用户执行,AGENT 不自行安装)
5. L1 金样本按 score 口径重核算(int 截断 ties 场景);L2/L3 回归
6. eps=1e-6 建议值待用户确认

# 占位未定义项

- 步骤重跑语义:待定义
