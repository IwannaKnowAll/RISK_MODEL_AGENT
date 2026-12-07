# 确定性节点 list

- 日期:2026-12-03 | 对应 todo_list.md 第 5、6 项
- 范围:WORKFLOW 19 步中可替换 Mock 的确定性工具节点;顺序事实源见 项目文档.md WORKFLOW,命名事实源见 AGENTS.md 2.4
- 现状:原 18 步确定性节点全部已实现(16 步 15 个工具脚本,stat_merge 承担 2 步,含 final_report;2026-12-04);SHAP贡献分析(shap_contrib_analysis)新步已实现(2026-12-07,feature/shap-contrib,WORKFLOW 19 步);mock_mode=true 时 tool_runner 路由到 tools/mocks/ 同名镜像

## 一、节点分类(19 步)

| 中文名 | 英文名 | 类型 | 真实工具脚本 | 现状 |
|---|---|---|---|---|
| 数据窥探 | data_peek | 确定性 | tools/csv_peek.py | 已实现 |
| 列角色推断 | column_role_infer | Agent 级(LLM 推断)+决策点 | agents/preprocess_agent.py | 已实现(Agent 内 LLM,2026-12-04) |
| 拼表前清洗 | pre_join_clean | 确定性 | tools/data_clean.py | 已实现 |
| 宽表连接 | data_join | 确定性 | tools/data_join.py | 已实现 |
| 缺失单一值统计 | missing_single_stats | 确定性 | tools/missing_single.py | 已实现 |
| IV衰减率统计 | iv_decay_stats | 确定性 | tools/iv_calc.py | 已实现 |
| PSI统计 | psi_stats | 确定性 | tools/psi_calc.py | 已实现 |
| 统计量宽表合并 | stat_wide_merge | 确定性 | tools/stat_merge.py | 已实现 |
| 规则初筛 | fst_var_select | 确定性(规则型) | tools/fst_var_select.py | 已实现 |
| 相关性聚簇 | correlation_cluster | 确定性 | tools/correlation.py | 已实现 |
| 预模型重要度 | pre_model_importance | 确定性 | tools/lgbm_importance.py | 已实现 |
| 统计量宽表补齐 | stat_wide_complete | 确定性(规则型) | tools/stat_merge.py(同一工具二次调用) | 已实现 |
| 指标终筛 | final_var_select | 确定性(规则型)+决策点 | tools/final_var_select.py | 已实现(工具部分;确认交互走调度 paused) |
| 贝叶斯寻参 | bayes_search | 确定性 | tools/bayes_search.py | 已实现 |
| SHAP贡献分析 | shap_contrib_analysis | 确定性(漂移计算)+LLM 建议(AGENTS 3.1 例外二) | tools/shap_contrib.py + agents/modeling_agent.py | 已实现(2026-12-07) |
| 超参挑选 | hyperparam_choose | Agent 级(排序呈现)+决策点 | agents/modeling_agent.py | 已实现(rank_trials TOP N 候选,2026-12-04) |
| 正式建模评估 | model_train_eval | 确定性 | tools/model_train.py | 已实现 |
| 模型保存 | model_save | 确定性(模型登记保存校验) | tools/model_save.py | 已实现 |
| 最终报告 | final_report | 确定性(xlsx 打包;LLM 解读=临时分析,不入本步计算) | tools/final_report.py | 已实现 |

- 确定性节点 16 步(15 个工具脚本,stat_merge 承担 2 步);Agent 级 2 步(column_role_infer/hyperparam_choose)不在本清单替换范围(属 todo 第 7 项,已于 2026-12-04 完成,见第三节末进度);SHAP贡献分析为混合节点(工具漂移计算+LLM 建议),已实现(2026-12-07)
- 决策点 3 处:列角色推断、指标终筛、超参挑选;其中指标终筛的工具计算部分属确定性,确认交互仍走调度 paused 机制

## 二、公共模块现状(tools/common/)

| 模块 | 现状 | 被依赖节点 |
|---|---|---|
| artifact.py | 已实现(信封/退出码/cli_main) | 全部 |
| io_utils.py | 已实现(加载/run_id/校验) | 数据链各步 |
| binning.py | 已实现(等频/边界应用/卡方合并) | iv_decay_stats、psi_stats、bayes_search、model_train_eval |
| metrics.py | 已实现(WOE/IV、PSI、AUC、KS) | iv_decay_stats、psi_stats、pre_model_importance、bayes_search、model_train_eval |
| rules.py | 已实现(screen_rules 保留条件判定 rule_passes + 参数校验 validate_rules,源自 mocks/_helpers 与 fst_var_select 迁移) | fst_var_select、final_var_select |
| score.py | 已实现(calc_score 概率转分数:clip[eps,1−eps] 后 int 向零截断) | bayes_search、model_train_eval |
| eval_tables.py | 已实现(lift/metric_cols/shape_stats/rank_label/bin_table/dist_stats/rank_trials/effect_row/effect_monthly) | bayes_search、shap_contrib_analysis、model_train_eval、final_report |

## 三、替换顺序(已确认:按 WORKFLOW 上游顺序,保证下游消费真实产物)

每节点流程:feature 分支实现 → L1 金样本单测(AGENTS 8.1)→ 真实工具 CLI 直调验证(消费上游真实产物)→ squash merge;全部完成后 mock_mode=false 一次性全链路回归。

真实原始输入(开发时参考/data/,.gitignore 排除,禁止入库):data_X1.csv、data_X2_子分.csv(两个 data_X)、data_Y_19.5w.csv(data_Y)。L1 测试仍只用合成/脱敏数据(AGENTS 8.2)。

| 序 | 英文名 | 工具 | 价值分层 | 前置 |
|---|---|---|---|---|
| 1 | data_peek | csv_peek.py | 规则型·轻 | — |
| 2 | pre_join_clean | data_clean.py | 规则型·轻 | 1 |
| 3 | data_join | data_join.py | 高价值 | 2 |
| 4 | missing_single_stats | missing_single.py | 高价值 | 3 |
| 5 | (公共计算) | common/binning.py + common/metrics.py | 高价值·前置 | 4;L1 金样本+toad/scipy/sklearn 对照 |
| 6 | iv_decay_stats | iv_calc.py | 高价值 | 5 |
| 7 | psi_stats | psi_calc.py | 高价值 | 5 |
| 8 | stat_wide_merge | stat_merge.py(合并) | 规则型 | 6、7 |
| 9 | fst_var_select | fst_var_select.py | 规则型 | 8 |
| 10 | correlation_cluster | correlation.py | 高价值 | 9 |
| 11 | pre_model_importance | lgbm_importance.py | 高价值 | 9、5 |
| 12 | stat_wide_complete | stat_merge.py(补齐) | 规则型 | 10、11 |
| 13 | final_var_select(工具部分) | final_var_select.py | 规则型 | 12 |
| 14 | bayes_search | bayes_search.py | 高价值 | 13 |
| 15 | model_train_eval | model_train.py | 高价值 | 14、5 |
| 16 | model_save | model_save.py | 规则型·轻 | 15 |

进度:第 1 项 data_peek 已完成(2026-12-03,53fece6):CSV-only+体积/内存预估,L1 金样本 12 例、全量门禁 25 例通过,真实数据三文件 CLI 直调合并信封验证通过;io_utils/mocks 同步删 Parquet 分支,requirements 与 AGENTS 9.1 删 pyarrow。

进度:第 2 项 pre_join_clean 已完成(2026-12-03,a3cdd55):列角色信封确认门禁+column_mapping 改名+仅 feature 列特殊值转 nan+ds 字符串化 mixed 解析(修 mock 整型 epoch 误析隐患)+month 派生,L1 金样本 13 例、全量门禁 38 例通过,真实数据三文件 CLI 直调验证通过(20w/20w/19.5w,month 跨 202505-202604 逐行与 ds 前 6 位一致);default_config data 段同步:data_x 列表化/column_mapping/month_derive_from 新增、date_cols 改名 ds_cols。

进度:第 3 项 data_join 已完成(2026-12-03,f4d1051):键角色校验(target/month/feature/exclude 禁作键)+多X无xk守卫+合并后yk存在/唯一校验+MultiIndex匹配计数+复用 io_utils 目标/月份校验,预检 precheck_pending/force 语义保持 mock;L1 金样本 22 例、全量门禁 60 例通过;真实数据验证(键按 Melody 约束:xk=[ds,id_number,mobile,test_id],yk=[ds,id_number,mobile]):X1↔X2 匹配率 97.511%(4978 行未匹配,预检待裁决,沙箱 force 仅验机制),Y 基表 19.5w 全匹配,宽表 19.5w 行 25 特征,base 142731/test 52269;default_config join_keys 拆为 x_join_x_keys/y_join_x_keys。

进度:第 4 项 missing_single_stats 已完成(2026-12-03,15f2d5f):新增 tools/common/stats_io.py(load_wide/feature_file_map,统计类公共读取,源自 mocks/_helpers);缺失率/单一值率实算+全空列 svr=1+feature 列宽表缺失→4;L1 金样本 8 例、全量门禁 68 例通过;真实数据 25 特征逐列独立手算一致(无缺失列、无单一值率>0.99 列);本步零 config 键。

进度:第 5 项 公共计算 binning/metrics 已完成(2026-12-03,5d05929):等频分箱(非空、常量列 [v,v] 退化、全空空边界)+边界应用(左闭右开、末箱含最大值、越界归首/末箱、空值 MISSING=-1)+卡方合并(相邻最小卡方逐轮合并、missing 不参与、期望 0 按 0.5 计);WOE/IV 与 PSI 占比 floor 1e-6 平滑;AUC/KS 直调 sklearn;L1 金样本 21 例、全量门禁 89 例通过,IV/PSI 与 toad 0.1.7 对照(无零格样本,toad 无平滑)、AUC/KS 与 sklearn 对照均 1e-6 内一致;toad 经清华镜像安装,仅 dev 对照。

进度:第 6 项 iv_decay_stats 已完成(2026-12-03,0ab7577):划分映射裁决落地(split==base_data→train+test、test_data→oot,写入 stats_agent.md「划分口径」,项目文档同步);边界仅基准非空样本定(等频 100→卡方 ≤6)套三口径,bins 明细用基准口径、末箱右闭、missing 箱始终呈现;iv_train_test<1e-6 衰减率 null+预警;缺参/非法参→missing_param/invalid_param;L1 金样本 12 例、全量门禁 101 例通过;真实数据 25 特征 CLI 直调验证(箱计数守恒、iv_part 求和一致、toad 对照 5 特征 1e-6 内一致);实测 iv_train_test 范围 0.000402-0.000982,远低于初筛阈值 0.02,业务裁决留待规则初筛(rule_screen)。

进度:第 7 项 psi_stats 已完成(2026-12-03,6eb9def):逐对比较独立切分(每对以 expected 群体非空样本等频 psi_bins=10 定边界套两群体,空值独立 missing 箱,占比 floor 1e-6);四口径 + monthly_detail 与 mock 同构;边界裁决落地:单月数据三个月度 max=0.0、oot 空集主口径 null+warning;缺参/非法参→missing_param/invalid_param;L1 金样本 13 例(含 toad.metrics.PSI 对照)、全量门禁 114 例通过;真实数据 25 特征 CLI 直调验证(195000 行/12 个月,月度明细长度与 max 一致性,toad 对照 3 特征取双方非空箱子集 1e-6 内一致——toad 零格产 NaN 无平滑,floor 路径由 L1 覆盖);实测 psi_train_test_vs_oot 范围 0.0000724-0.2573,fuzhu_sb_s 超初筛阈值 0.25;psi_adjacent_month_max 最大 zc 0.4327,业务裁决留待规则初筛(rule_screen)。

进度:第 8 项 stat_wide_merge 已完成(2026-12-03,931e2d0):三统计信封剔明细列(bins/monthly_detail/warning)按 file_name+feature 外连接,落 data/{run_id}_stat_wide.csv;集合一致性裁决落地:三表 (file_name,feature) 集合不一致→invalid_data(退出码 4),不做静默 null 兜底;不预留瀑布键(由 var_screen 写回);本步零 config 键;L1 金样本 10 例、全量门禁 124 例通过;真实数据全链 CLI 验证(25 行 10 统计列,data_X1 20/data_X2_子分 5,逐格与上游一致);complete 相位留 stub 至第 12 项。

进度:第 9 项 rule_screen 已完成(2026-12-03,d5a9840):copy mock 判定逻辑(逐规则顺序评估存活指标、null 跳过+预警、warn 仅标记、exclude 剔除、gain_ratio 跳过、psi_* 通配);rule_passes/_OPS 迁 tools/common/rules.py(var_select 复用,mocks 改引用);新增 screen_rules 缺参/非法校验(missing_param/invalid_param);裁决落地:存活 0→business_error(退出码 2)零写回,提示调阈值重跑;L1 金样本 17 例、全量门禁 141 例通过;真实数据沙箱双场景验证:默认阈值 25 指标全剔(iv 全部低于 0.02)→exit 2 零写回;沙箱 iv 阈值放宽 0.0001(不改 default_config)→存活 19/25,瀑布 11 条与独立重算一致;剔除 6:f20/fuzhu_gl_s/fuzhu_xw_s(iv_oot<0.0001)、fuzhu_dt_s(psi_vs_first_month_max 0.681)、fuzhu_sb_s(psi_train_test_vs_oot 0.2573)、zc(psi_adjacent_month_max 0.4327);后续第 10-16 项真实数据验证沿用放宽阈值沙箱配方。

进度:第 10 项 correlation_cluster 已完成(2026-12-03,48a6cf7):load_stat_wide/survivors 迁 tools/common/stats_io.py(copy 自 mocks/_helpers,mocks 不动;survivors 加 kept 列缺失→invalid_data 校验,第 11 项复用);皮尔森直调 scipy.stats.pearsonr(全量宽表、成对完整观测),并查集/簇号首现顺序/输出 schema 与 mock 同构;裁决落地:退化对(完整观测<2 或对内零方差)直接跳过不入 corr_pairs 不并簇,corr_cluster_r 合法域 (0,1]、判定严格 |r|>阈值;L1 金样本 19 例(含 scipy 对照)、全量门禁 160 例通过;真实数据沙箱验证(放宽阈值配方,存活 19):171 对、抽查 5 对 r 与 scipy 1e-6 内一致、簇与独立并查集重算一致,阈值 0.8 下 19 簇全单例。

进度:第 11 项 pre_model_importance 已完成(2026-12-03,ad97c5c):lightgbm 固定 pre_model_params 训练(train+test)/oot 验证,不寻参不早停,NaN 原生处理;gain 归一化降序编 rank(并列按存活顺序),输出 schema 与 mock 同构;裁决落地:num_iterations=200 入 pre_model_params(default_config 同步)、oot 空集或标签单一类别→AUC/KS null+warning、总 gain=0→gain_ratio 全 0 正常落库;L1 金样本 25 例(独立重训 gain 1e-6 对照、sklearn AUC/KS 对照、重跑逐位一致)、全量门禁 185 例通过;真实数据沙箱验证(放宽阈值配方,存活 19):gain 逐列与独立重训 1e-6 内一致,oot_auc=0.5011/oot_ks=0.0093,top3 f7/f8/f15。

进度:第 12 项 stat_wide_complete 已完成(2026-12-04,f99e797):copy mock 补齐逻辑(cluster_id/gain/gain_ratio/rank 按 feature 映射并入,剔除指标自然填 null,原地更新宽表 csv,kept/reason 保留);裁决落地:严格集合校验——correlation_cluster 与 pre_model_importance 的 feature 集合须一致且等于宽表 kept==True 存活集合,不一致→invalid_data(退出码 4),kept 列缺失同 4;本步零 config 键;L1 金样本 12 例(逐格手算、重跑幂等、集合不一致/kept 缺失/信封缺失)、全量门禁 196 例通过(删过时 stub 断言 1 例);真实数据沙箱验证:25 行 19 填值与上游 artifact 逐格一致、6 剔除全 null。

进度:第 13 项 var_select(工具部分)已完成(2026-12-04,74ff362):copy mock 判定逻辑(初筛剔除沿用 reason、簇内按 rep_stat 降序稳定排序取代表、drop_low_importance=true 时 gain_ratio exclude 规则 null 跳过);validate_rules 迁 tools/common/rules.py(var_screen 改引用);新增校验:cluster_representative 枚举 iv/importance、drop_low_importance 须 bool、缺 kept/补齐列→invalid_data;裁决落地:selected==0 正常落库空清单(user_confirmed=false)交决策点裁决;L1 金样本 15 例、全量门禁 211 例通过;真实数据沙箱验证:阈值 0.8 全单例 selected 19/dropped 6,降阈值 0.5/0.1 仍全单例(真实特征最大 |r|≤0.1),簇内去重路径由 L1 合成场景覆盖,selected 与独立重算逐位一致。决策点确认交互仍走调度 paused 机制,不在本项。

进度:第 14 项 bayes_search 已完成(2026-12-04,0b5f62f):Optuna TPE 真实实现;裁决落地:base_data 行 train_test_split(test_size=data.model_split.test_size, random_state=trial 采样值)→train/test,test_data→oot 仅报告不入目标函数;random_state 为 search_space 必需维度,同值两用(划分种子+LightGBM seed),TPE_seed 独立默认 42;lgb.train 以 test 早停(num_boost_round=200/early_stopping_rounds=10),best_iteration 预测;trials=全部 n_trials 行扁平 dict(参数+importance_features+n_trees+train/test/oot KS/AUC/LIFT 18 列+PSI 3 列+objective_value+overfit),目标值降序稳定排序,best_params=首行;过拟合目标值减 1.0;oot 空/单类→null+warning;config 改名 sampler_seed→TPE_seed、新增 model_split/num_boost_round/early_stopping_rounds/lift_points,mocks 同步;L1 金样本 38 例(trial0 独立重训对照 KS/AUC/LIFT/PSI 手算 1e-6、重跑逐位一致 L3)、全量门禁 249 例通过;真实数据沙箱验证:19.5w 行 12 步全链 exit 0,19 特征 6 trials 表列齐全排序正常。

进度:第 15 项 model_train_eval 已完成(2026-12-04,9ecc91d):训练口径与 bayes_search 完全一致(复用其 ALIAS/FIXED/_lift/校验),chosen_params 必含 random_state;base_data 划分 train/test、test 早停、best_iteration 预测;裁决 A 案落地:训练后 booster.save_model 落 models/{run_id}_model.txt(num_iteration=best_iteration),信封登记 model_path;评估指标对齐寻参 trials 行口径(importance_features/n_trees/KS/AUC/LIFT 18 列/PSI 3 列,无 trial_id/objective_value/overfit),保留 oot_bin_table(oot 分数自身等频 eval_bins 箱)与 score_psi(base 全体分数 vs oot,等频 psi_bins);oot 空/单类→相关全 null+warning;L1 金样本 34 例(同参独立重训对照 1e-6、模型文件加载/树数/预测逐位一致、重跑逐位一致 L3)、全量门禁 283 例通过;真实数据沙箱验证:19.5w 行 13 步全链 exit 0,19 特征 185 树,oot_auc=0.6704/oot_ks=0.2514/score_psi=0.000335。

进度:第 16 项 model_save 已完成(2026-12-04,1412ee1):裁决 A 案落地,措辞改「模型登记保存校验」——模型文件由 model_train_eval 落盘,本步读上游信封 model_path,校验文件存在+lgb.Booster 可加载+特征名与 var_select selected 一致,任一失败 business_error 提示重跑上游;落库 {model_path, summary},本步零 config 键;L1 金样本 9 例(文件缺失/损坏/特征名不一致/上游缺失)、全量门禁 292 例通过;真实数据沙箱验证:14 步全链 exit 0,登记 model_path 与上游信封一致、模型可加载特征名一致。确定性节点 16 项全部完成,mock_mode=false 全链路 L2 回归已通过(见第四节)。

进度:score 评估体系实现轮完成(2026-12-04,feature/score-eval-impl):新建 tools/common/score.py+eval_tables.py;bayes_search/model_train_eval 指标统一 score 口径(expn=150/intv=300/eps=1e-6,用户裁决),trials 加 {train,test,oot}_shape/_rank 6 判断列,model_train_eval oot_bin_table 扩展为 bin_tables{train,test,oot}+distribution_stats;final_report 实现(tools/final_report.py,读 model_train_eval 信封产 reports/{run_id}_final_report.xlsx,7 sheet:参数与特征/指标总览/LIFT/PSI/分箱排序/分布统计/score_psi,4 图,零 config 键,xlsxwriter 缺失→tool_missing);agents/analysis_agent.py 接 run_tool 真实路径,final_report_mock schema 对齐;L1 金样本按 score 口径重核算(int 截断 ties),新增 test_score_eval/test_final_report,全量门禁 354 例通过。

进度:todo 第 7 项 LLM 节点适配器完成(2026-12-04,feature/llm-node-adapter):新建 agents/llm_client.py(oai_toolfix/deepseek-flash/DEEPSEEK_API_KEY 环境变量/use_raw_api 全流调用),main.py 接线;eval_tables.rank_trials(trials 全指标列抽取+status 列 overfit→Fail、params_sort_rules Σweight×metric 降序并列 trial_id 升序、TOP top_n_trials=50、metric 缺失/null→BusinessError,排序规则 config 化预留 UI 自定义);hyperparam_choose 真实(read_latest bayes_search→rank_trials→candidates/sort_rules/chosen_params=首行参数列,chosen_by=user、user_confirmed=false);column_role_infer 真实(确定性覆盖优先级:规范名>config target/month 命中>字典成员>LLM,pending 列送内部 LLM,prompt 模板 run 级 config prompts.column_role_infer,解析失败重试≤max_retries,非法/exclude→兜底 X feature/Y target,suspect 字典缺失标记,跨 run 历史确认注入,manual 空表,config data_x/data_y 回写);main_agent.py 系统消息注记报错介入全局约束(口径 AGENT/main_agent.md);修复 call_llm stream=False 与 use_raw_api 冲突(先重现测试后修复,全流消费取末块);新增单测 rank_trials 金样本+hyperparam_choose 4 例+column_role_infer 10 例(fake LLM)+llm_client 契约 2 例,scheduler 旧 stub 断言改失败停止断言,全量门禁 373 例通过;真实沙箱合成数据+真实 LLM 验证 column_role_infer 通过(cust_no→test_id、日期列→ds、字典缺失列兜底 feature+suspect、连接键组合与 config 回写正确),日志与沙箱验后已删。

进度:todo 第 8 项链路压测/幂等/边界验收完成(2026-12-04,feature/stress-idempotency-boundary):A1 真实全链路 L2 测试入常规门禁(tests/test_l2_real_workflow.py,1000 行合成 seed42、mock_mode=false 全 18 步、n_trials=6,唯一 LLM 节点以桩替换零真实网络;结构性断言 17 artifact/信封 schema/特征数单调不增/模型与 xlsx 产物,19s 通过);A2 压测独立脚本 tests/stress_run.py(pytest 不收集,逐步计时+峰值内存,临时沙箱成功即清理不留 .log),20 万行 seed42、n_trials=20 全链路 exit 0:数据生成 1.70s、全链路合计 29.38s、峰值内存 369MB;耗时前三 bayes_search 7.63s、iv_decay_stats 2.75s、pre_model_importance 2.57s,其余各步均 ≤2.3s,无超时风险(默认 tool_timeout_seconds=600 充裕)。B 幂等补测 12 例(11 工具同输入重跑 results/summary 逐位一致+产出文件字节断言,final_report xlsx 剔除内嵌创建时间成员后逐 zip 成员比对;调度 done 后重复 advance no-op、artifacts 字节不变),未发现幂等性问题;C 边界补测 11 例(bayes/model_train 全缺失列/常量列/单月、iv 标签全 0/单月、data_clean/data_join 全缺失/常量列透传、data_join 标签全 0),全部优雅退化未发现 bug;全量门禁 397 例通过,todo 第 8 项完成。

进度:第 11 项 pre_model_importance 改全量 K 折完成(2026-12-07,feature/pre-model-kfold,推翻 12-03「base 单次训练+oot 验证、不早停」裁决):全量宽表(含 oot 行)KFold(shuffle,seed 读新增 config lgbm.kfold={n_splits:5,seed:42,early_stopping_rounds:10}),每折训练折训练、验证折早停,num_iterations 作轮数上限;gain K 折求和后全特征归一得 gain_ratio,rank 按汇总 gain 降序(并列按存活顺序),新增 gain_pos_folds(gain>0 折数)/fold_inclusion_rate(次数/k);oot_auc/oot_ks 改 cv_auc/cv_ks(各折验证折均值),验证折单一类别折跳过、全部折无效→null+warning;样本数<n_splits→invalid_data;kfold 缺参/非法参校验同 pre_model_params 模式;stat_wide_complete 并入列扩为六列(含新两字段),mocks 两文件同步 schema;L1 金样本 56 例(独立 KFold 重训 gain/正折数 1e-6 对照、sklearn 逐折 AUC/KS 均值对照、单一类别折跳过、重跑逐位一致)、全量门禁 425 例通过。

进度:最终报告大修完成(2026-12-07,feature/report-effect-overhaul,裁决 2026-12-07):model_train_eval 新增模型效果表 effect_overall(test+oot 合并群体,oot 空→退化 test)与 effect_monthly(全量 train+test+oot 按 data.month_col 分组,Total 行+逐月行 month 升序),字段 total/bad/bad_rate/ks/auc/lift_*(分位点复用 search.lift_points,单尾 k=max(1,ceil(p*n)) 口径);common/eval_tables.py 新增 effect_row/effect_monthly(一次全局排序+坏数前缀和聚合算 LIFT,禁逐月循环切片重算,逐月 KS/AUC 组连续切片);单一类别群体/月 KS/AUC/LIFT 置 null;month 列缺失→invalid_data;final_report 改 6 sheet:参数与特征/模型效果(纯表两模块零计算纯抽取,无图)/PSI/分箱排序/分布统计/score_psi,删「指标总览」长列表与「LIFT」sheet(图 4→3),本步仍零 config 键;L1 新增效果表金样本/单类月/month 缺失/oot 退化边界,全量门禁 433 例通过。

进度:最终报告二轮完成(2026-12-07,feature/report-round2,squash 合回 main2-min_finish 872702d,tag V3.9):model_train_eval 新增三键 score_psi_monthly(全量行按月分组,adjacent_month/vs_first_month/vs_last_month 三基准月度 PSI 序列,等频 psi_bins 定边界,单月→空)、score_dist_plots({train,test,oot} 等宽直方图 binning.dist_plot_bins=20+gaussian_kde 100 点网格缩放至 counts 量纲,score 单一唯一值→kde null)、feature_info(读 stat_wide_merge 宽表按 features 纯抽取+最终模型 gain/rank,行按 rank 升序,特征行缺失→invalid_data);输入新增 stat_wide_merge 信封;final_report 6 sheet 更名:参数与特征/模型效果/模型稳定性/分箱排序/分布统计/入模变量信息(原 PSI sheet 更名模型稳定性并并 score_psi_monthly 三明细表,原 score_psi sheet 删除,分布统计加三张直方图+kde 组合图);modeling_agent.md/analysis_agent.md 手册同步;全量门禁 446 例通过。

进度:SHAP贡献分析实现轮完成(2026-12-07,feature/shap-contrib):bayes_search 抽取 train_trial 复用函数(寻参与 SHAP 共用单 trial 训练,划分/早停/别名口径完全一致);新建 tools/shap_contrib.py(rank_trials 按 params_sort_rules 取 TOP shap_top_n=20,逐 trial 重训,booster.predict(pred_contrib=True) 精确 TreeSHAP 在 raw margin 上算 test/oot 两群体,drift_table+摘要 3 列 shap_max_drift_ratio/shap_max_drift_feature/shap_mean_share_delta+cross_trial 按 mean_share_delta 降序;oot 空/单类或 Σmean_abs_shap=0→null+warning;llm_advice 工具侧 null 占位);modeling_agent 新增 shap_contrib_analysis 步(tools 落库后读漂移表调 LLM 写回 llm_advice={text,note:"仅参考建议，不构成决策"},AGENTS 3.1 例外二,MOCK 不调 LLM),hyperparam_choose candidates 按 trial_id 纯抽取 SHAP 摘要 3 列(TOP 之外/退化→null,排序不消费 shap 列);scheduler 注册 WORKFLOW 19 步;default_config 新增 shap_top_n=20;mocks/shap_contrib.py 镜像同步(TPE_seed 确定性伪造漂移);L1 新增 18 例(share/share_delta 手算金样本、SHAP 可加性 Σcontrib+bias==raw margin 1e-6、独立重训对照、退化边界、重跑逐位一致 L3)+hyperparam SHAP 列 2 例,L2 两测试更新 19 步/19 文件,全量门禁 466 例通过。

## 四、mock 路由(已确认:保留全局开关)

- mock_mode 全局布尔不改,tool_runner 路由零改动
- 逐节点验证方式:真实工具以 CLI 直调(AGENTS 4.1),上游依赖用已落地真实 artifact/csv;不依赖调度路由
- 16 项全部实现并单测通过后,mock_mode=false 整体切换,跑 L2 全链路回归

进度:mock_mode=false 全链路 L2 回归已通过(2026-12-04):临时沙箱脚本(验后已删),1000 行合成数据固定 seed42、6 特征、跨年月份,n_trials=6;沙箱放宽 iv 类阈值至 0.0001、psi 类 exclude 至 10.0(每月仅 100 行月份 PSI 噪声大,非代码问题)。data_peek 真实 CLI 逐文件→scheduler.advance 推进:第一次 advance 正确 paused 于 var_select(selected=6);模拟用户确认写回信封 user_confirmed=true(与 tests/test_l2_workflow.py _confirm 同源);hyperparam_choose 以 bayes best_params 模拟确认;最终 stopped 于 final_report tool_missing(占位 stub,范围外)。断言全过:16 项信封 success+schema 合法、waterfall 存在、特征数单调 6>=6>=6==6==6、模型文件可加载且特征名/树数与信封一致、model_save 与 model_train_eval model_path 一致、errors/ 仅 hyperparam_choose+final_report 两个范围外 stub。回归指标:24 树,oot_auc=0.9927/oot_ks=0.9298(合成强信号)。Agent 级两步(column_role_infer/hyperparam_choose)真实实现仍属 todo 项 7;final_report 已于 score 评估体系实现轮落地(见第三节末进度)。

进度:多X部分键拼表迭代完成(2026-12-07,ea88f78,重构前备份 V3.4):data_join 改顺序累积+逐步键交集(基文件=可用 x 键最多的 X,并列按 config 登记顺序;每步键=该文件可用键 ∩ 累积键集,交集为空→invalid_data),允许部分键 data_X;确认校验放宽并集覆盖(每个 x 键存在于至少一个 X 且每个 X 至少 1 个可用 x 键,y 键存在于 Y 与至少一个 X,合并后存在性由工具兜底校验);重复匹配改各 X 按可用 x 键子集查;预检与正式连接同口径(同顺序同每步键集,results.steps 替代 pairs),join_details 每步含 keys;column_role_infer 信封增 key_matrix 文件×键可用性矩阵(角色表确定性派生,真实与 mock 同口径);csv_peek/pre_join_clean/调用链/config 键不变,LLM 不新增点位;新增 9 用例(3X 部分键金样本/交集为空/子集重复/y 键并集覆盖/key_matrix/L2 部分键场景),全量门禁 406 例通过。
