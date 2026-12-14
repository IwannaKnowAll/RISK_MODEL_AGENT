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
9. 完善功能、tools，补足功能链路，最后再进前端
10. 用户侧产品功能:工作流编排画布、任务列表、详情页、人工干预入口
11. 运维体系:埋点、监控、告警、日志检索、版本管理
12. 完善harness：
    1. 上下文context怎么管理
    2. memory怎么保存
       1. 长短期记忆的策略，分别是什么
    3. tools call 如何设计（着重优化）、tools和LLM推理的时机
       1. 权限问题
       2. 阶段状态问题
    4. 长任务如何编排（考虑加回退，如：SHAP分析后发现某些指标异常，删除后重跑）
    5. 出错怎么办？策略是什么？
       1. 断点续传？
       2. 从头开始？
    6. harness的评测

# 裁决记录

## 2026-12-04 score 评估体系裁决(文档轮+实现轮已落)

- 三步关系:贝叶斯寻参(bayes\_search)计算层 → 超参挑选(hyperparam\_choose)展示决策层(零计算) → 正式建模评估(model\_train\_eval)验证层(落全量明细表) → 最终报告(final\_report)打包解读层
- 概率转分数 calc\_score:score=int(ln((1−pred)/pred)×expn/ln2−intv),pred 先 clip\[eps,1−eps];expn=150、intv=300(用户给定),eps=1e-6(用户已确认);两阶段 KS/AUC/LIFT/PSI 统一在 score 上算;口径事实源 AGENT/modeling\_agent.md「score 口径」
- trials 新增 {train,test,oot}\_shape/\_rank 6 判断列,分箱/分布明细表不入寻参信封;shape\_rules 默认 q\_low=0.1/q\_high=0.9/spread\_min=50/pile\_max=0.05/skew\_max=2(用户已认可)
- model\_train\_eval:oot\_bin\_table 扩展为 bin\_tables{train,test,oot} + distribution\_stats,score\_psi 保留,summary 不变
- final\_report:分 sheet 产 reports/{run\_id}\_final\_report.xlsx(依赖 xlsxwriter);LLM 解读=临时分析,结论不落库,固定标注「仅临时分析，结论仅作参考」;AGENTS.md 3.1 增唯一例外,3.2/6.3 同步引用

# 实现记录(score 评估体系,2026-12-04 完成,feature/score-eval-impl)

1. 高危备份 tag V3.2 已推送;eps=1e-6 用户确认;xlsxwriter 3.3.5 用户安装
2. 新建 tools/common/score.py(calc\_score)、tools/common/eval\_tables.py(lift/metric\_cols/shape\_stats/rank\_label/bin\_table/dist\_stats)、tools/final\_report.py(7 sheet xlsx,零 config 键)
3. tools/bayes\_search.py trials 加 {train,test,oot}\_shape/\_rank 6 判断列;tools/model\_train.py results=bin\_tables{train,test,oot}+distribution\_stats(替代 oot\_bin\_table);两阶段指标统一 score 口径
4. agents/analysis\_agent.py final\_report 接 run\_tool 真实路径;final\_report\_mock schema 对齐(xlsx\_path/sheets/source\_artifacts)
5. L1 金样本按 score 口径重核算(int 截断 ties);新增 tests/test\_score\_eval.py、tests/test\_final\_report.py;L2/L3 回归,pytest 354 passed

## 2026-12-04 LLM 节点适配器裁决(todo 第 7 项,文档轮+实现轮已落)

- 超参评价规则:硬淘汰只保留 overfit 一条——trials 起 status 列,overfit=true→Fail 否则 Success;其余硬规则直接删除,视为错误返回错误码;按 params\_sort\_rules 加权排序(默认 oot\_ks 1 倍权重降序,Σweight×metric,并列 trial\_id 升序),默认取 TOP top\_n\_trials=50 候选,不出理由(筛选按规则硬规定);排序规则 config 化,预留未来 UI 自定义
- 候选对比表:寻参时计算的所有指标(含分布/单调 shape/rank 判断列)全部抽取进候选表供用户挑选
- 报错介入全局约束:工作流中任一位置出现报错(信封 status 非 success 或退出码非 0),主 Agent 必须介入分析报错原因,不止转达 hint;口径事实源 AGENT/main\_agent.md「报错介入(全局约束)」,main\_agent.py 系统消息注记引用

# 实现记录(LLM 节点适配器,2026-12-04 完成,feature/llm-node-adapter)

1. 高危备份 tag V3.3 已推送;agents/llm\_client.py 新建(oai\_toolfix/deepseek-flash/DEEPSEEK\_API\_KEY 环境变量/use\_raw\_api),main.py 接线
2. eval\_tables.rank\_trials + L1 金样本;hyperparam\_choose 真实实现(candidates/sort\_rules/chosen\_params=首行参数列,chosen\_by=user、user\_confirmed=false)+4 单测
3. column\_role\_infer 真实实现:确定性覆盖(规范名>config target/month 命中>字典成员)+pending 列内部 LLM(run 级 prompt 模板,重试≤max\_retries)+非法/exclude 兜底+suspect+跨 run 历史注入+manual 空表+config 回写;10 单测(fake LLM)
4. main\_agent.py 报错介入注记;修复 call\_llm 全流调用(use\_raw\_api 仅支持 stream=True,先重现测试后修复,契约单测 2 例防回归)
5. scheduler 旧 stub 断言改失败停止断言;全量门禁 373 例通过;真实沙箱合成数据+真实 LLM 验证 column\_role\_infer 通过,日志与沙箱验后已删

# 实现记录(链路压测/幂等/边界验收,2026-12-04 完成,feature/stress-idempotency-boundary)

1. A1 真实全链路 L2 测试入常规门禁:tests/test\_l2\_real\_workflow\.py(1000 行合成 seed42,mock\_mode=false 全 18 步,n\_trials=6,LLM 桩替换零真实网络,结构性断言 17 artifact/信封 schema/特征数单调不增/模型与 xlsx 产物)
2. A2 压测独立脚本 tests/stress\_run.py(pytest 不收集,逐步计时+峰值内存,临时沙箱成功即清理):20 万行 seed42、n\_trials=20 全链路 exit 0,合计 29.38s、峰值 369MB,耗时前三 bayes\_search 7.63s/iv\_decay\_stats 2.75s/pre\_model\_importance 2.57s,结果登记 确定性节点list.md
3. B 幂等补测 12 例:11 工具同输入重跑 results/summary 逐位一致(产出文件附加字节断言;final\_report xlsx 剔除内嵌创建时间成员后逐 zip 成员比对)+调度 done 后重复 advance no-op(artifacts 字节不变);未发现幂等性问题
4. C 边界补测 11 例:bayes/model\_train 全缺失列/常量列/单月各 3 例、iv 标签全 0/单月 2 例、data\_clean 与 data\_join 全缺失/常量列透传、data\_join 标签全 0;全部优雅退化,未发现 bug
5. 全量门禁 pytest tests/ -q 397 例通过;纯测试迭代不涉高危备份;「步骤重跑语义:待定义」占位不动

## 2026-12-07 SHAP贡献分析裁决(文档轮已落,实现轮待批)

- 新增 WORKFLOW 步 SHAP贡献分析(shap\_contrib\_analysis),建模 Agent,位于贝叶斯寻参(bayes\_search)与超参挑选(hyperparam\_choose)之间,无决策点;注册表 18→19 步
- 口径:test→oot 衰减归因;复用 rank\_trials 取 TOP shap\_top\_n(默认 20,config 新键),逐 trial 按 bayes\_search 同口径重训,LightGBM pred\_contrib 精确 TreeSHAP 零新增依赖;share=群体内 mean\_abs\_shap 占比,share\_delta=|share\_oot−share\_test| 有界 \[0,1]
- LLM 调整建议落库 llm\_advice:AGENTS.md 3.1 增例外二,固定标注「仅参考建议，不构成决策」;hyperparam\_choose candidates 加 SHAP 漂移摘要 3 列(纯抽取,TOP shap\_top\_n 之外 trial 置 null),排序逻辑不消费 shap 列
- 实现轮待做:tools/shap\_contrib.py + mocks 镜像 + agents/modeling\_agent.py 新步函数与加列 + scheduler 注册 + default\_config shap\_top\_n + L1 金样本/L2 19 步/L3 复现

# 占位未定义项

- 步骤重跑语义:待定义
