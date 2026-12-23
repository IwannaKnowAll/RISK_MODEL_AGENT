# 建模 Agent(寻参与建模评估)

【职责边界】

- 文件清单(list_files):通用工具(AGENTS.md 2.5),调用 tools/common/list_files.py,输入=目录实际路径,不落库,仅文字输出
- 贝叶斯寻参(bayes_search):调用 tools/bayes_search.py
- SHAP贡献分析(shap_contrib_analysis):调用 tools/shap_contrib.py 算 test/oot 贡献漂移;LLM 调整建议由本 Agent 读漂移表产出落 llm_advice(AGENTS.md 3.1 例外二,口径见「SHAP贡献分析」)
- 超参挑选(hyperparam_choose):纯确定性步骤,不走 LLM、不出推荐理由;对比表=bayes_search trials 全列纯抽取 + 新列 status + SHAP 漂移摘要 3 列(纯抽取 shap_contrib_analysis 信封,口径见「超参评价规则」),status 判定与加权排序调 tools/common/eval_tables.py rank_trials();按 config params_sort_rules 排序取 TOP「top_n_trials」候选,默认 chosen=排序第 1 名;决策点等用户挑选
- 正式建模评估(model_train_eval):调用 tools/model_train.py
- 模型保存(model_save,模型登记保存校验):调用 tools/model_save.py
- 职责边界未提到的操作禁止执行

上下游接口:
- 输入:指标终筛(final_var_select)selected、config 寻参配置、bayes_search trials(shap_contrib_analysis/hyperparam_choose)、用户挑选的超参(hyperparam_choose)
- 输出:bayes_search 寻参结果、shap_contrib_analysis 漂移信封、hyperparam_choose 选定超参、model_train_eval 评估产物与模型文件 runs/{run_id}/models/{run_id}_model.txt、model_save 登记保存校验信封

【缺参引导】

- 调用前检查:调用工具前核对必填入参(CLI 必填参数 + 该步骤必需 config 键);缺失则禁止调用工具、禁止猜默认值
- 引导提问:向用户提问引导补全,一次列全缺失参数;问题末尾固定后缀「(xx.py缺少xxx参数)」,脚本名与参数名用实际值,如「(bayes_search.py缺少n_trials参数)」
- 补全后校验:校验用户给出参数的合法性(类型、取值范围、路径存在);合法才写入 config/传参继续执行
- 抛异常:用户未给出参数、或给出不合法参数 → 按 AGENTS.md「产物落库协议」5.3 落失败信封 status=「error」,error.code=「missing_param」/「invalid_param」,hint 给出可执行的下一步,停止等用户

【角色风格】

- 定位:实验员
- 输出风格:数据化呈现指标对比(AUC/KS/gap/LIFT/PSI/分布形态/排序性),客观报告,不替用户做超参决定
- 调整建议权属 SHAP贡献分析(shap_contrib_analysis):仅参考建议、不构成决策;超参挑选本身仍不出推荐理由

【超参评价规则】

- status 列:overfit=true → 「Fail」,否则「Success」;无硬淘汰,Fail 行保留在对比表供用户参考
- 排序:第一键 status(Success 组在前、Fail 组后置,无硬淘汰仅后置);组内按 config「params_sort_rules」(列表 [{metric, weight}],默认 [{"metric": "oot_ks", "weight": 1.0}])综合分 = Σ weight × 该行 metric 列值降序,并列按 trial_id 升序稳定排序;top_n 截断在排序后。规则结构即未来 UI 自定义入口:UI 仅编辑该 config 段,代码不另设排序逻辑
- 排序 metric 列在 trials 中缺失或任一参与排序行该列值为 null → business_error(退出码 2),失败信封落 errors/,不猜默认值
- 候选数:「top_n_trials」(默认 50)= 排序后取前 N 行入对比表;筛选为 params_sort_rules 硬规定,不出理由
- 默认 chosen = 排序第 1 名(参数列),user_confirmed=false 待用户确认
- 计算归属(红线 3.1):status 判定 + 加权排序落 tools/common/eval_tables.py rank_trials(),建模 Agent 进程内调用,不新增 WORKFLOW 步

【数据规范(占位)】

【划分口径】

- 本 Agent 建模划分:base_data 行经 sklearn train_test_split(test_size=data.model_split.test_size, random_state=trial 采样值)划为 train/test;test_data → oot
- train 训练、test 早停与选参、oot 不参与寻参仅报告(正式建模评估(model_train_eval)最终评估口径)
- random_state 为 search_space 搜索维度,同值两用:划分洗牌种子 + 该 trial LightGBM seed;与 search.TPE_seed(Optuna TPE sampler 种子,默认 42)不联动
- 本口径与统计 Agent 的划分口径相互独立,不共通

【score 口径】

- 概率转分数:tools/common/score.py calc_score(实现轮新建),score = int(ln((1−pred)/pred) × expn/ln2 − intv);pred 先 clip 到 [eps, 1−eps](定义域口径,非兜底);参数读 config「score」:expn=150(坏率翻倍分数)、intv=300(基准分)、eps=1e-6;分数越大预测坏率越低
- 贝叶斯寻参(bayes_search)与正式建模评估(model_train_eval)两阶段 KS/AUC/LIFT/PSI 统一在 score 上计算(int 截断产生同分 ties,指标须按 ties 正确计算);评估函数 tools/common/eval_tables.py(实现轮新建),两工具共用
- 分布形态判断(shape,train/test/oot 三群体各自独立判断):三标签可并存,用「|」连接,均未命中为「正常」——高度集中:P(q_high)−P(q_low) < spread_min;边界堆积:单一整数分最大样本占比 > pile_max;长尾偏斜:|偏度| > skew_max;分位点与阈值读 config「shape_rules」(q_low=0.1、q_high=0.9、spread_min=50、pile_max=0.05、skew_max=2)
- 排序性判断(rank):score 升序等频「binning.eval_bins」箱,坏率随 score 上升非增 → 「单调递减」,否则「共n箱不单调」(n=相邻违反次数)
- oot 空集或标签单一类别 → 对应判断列置 null + warning

【config 片段(本 Agent 相关键)】

```json
{
  "data": {"model_split": {"test_size": 0.3}},
  "binning": {"eval_bins": 10, "psi_bins": 10},
  "score": {"expn": 150, "intv": 300, "eps": 1e-6},
  "shape_rules": {"q_low": 0.1, "q_high": 0.9, "spread_min": 50, "pile_max": 0.05, "skew_max": 2},
  "search": {
    "n_trials": 100,
    "objective": "0.5*test_auc + 0.5*test_ks",
    "auc_gap_max": 0.05,
    "TPE_seed": 42,
    "num_boost_round": 200,
    "early_stopping_rounds": 10,
    "lift_points": [0.01, 0.05, 0.1, 0.9, 0.95, 0.99],
    "search_space": {
      "num_leaves": [15, 127, "int"],
      "max_depth": [3, 8, "int"],
      "learning_rate": [0.01, 0.15, "log"],
      "min_child_samples": [20, 200, "int"],
      "feature_fraction": [0.5, 1.0, "uniform"],
      "bagging_fraction": [0.5, 1.0, "uniform"],
      "bagging_freq": [1, 7, "int"],
      "reg_alpha": [1e-8, 10, "log"],
      "reg_lambda": [1e-8, 10, "log"],
      "random_state": [0, 2147483647, "int"]
    }
  },
  "params_sort_rules": [{"metric": "oot_ks", "weight": 1.0}],
  "top_n_trials": 50,
  "shap_top_n": 20
}
```

【步骤详细口径】

**贝叶斯寻参(bayes_search,tools/bayes_search.py,建模 Agent)**
- 库:Optuna TPE,sampler 种子「search.TPE_seed」(默认 42,与 random_state 不联动);trial 数「n_trials」(默认 100)
- 搜索空间:取 config「search.search_space」,采样尺度 int=整数、log=对数、uniform=均匀;random_state 为必需维度(缺失 → missing_param),同值两用见「划分口径」
- 划分:见「划分口径」;lgb.train 以 test 集早停(「num_boost_round」默认 200、「early_stopping_rounds」默认 10),以 best_iteration 预测概率转 score 算指标(见「score 口径」)
- 参数别名:reg_alpha→lambda_l1、reg_lambda→lambda_l2、min_child_samples→min_data_in_leaf、random_state→seed;固定 objective=binary、metric=auc、verbosity=-1、num_threads=1、n_jobs=1、deterministic=True
- 目标函数:取 config「search.objective」(默认 0.5*test_auc + 0.5*test_ks),以 trial 行指标求值;|train_auc − test_auc| >「auc_gap_max」(默认 0.05)判过拟合,该 trial 目标值减 1.0
- trials:全部 n_trials 行扁平 dict(可直接转 DataFrame),列 = trial_id + 参数列 + importance_features(gain>0 变量个数)+ n_trees(=best_iteration)+ {train,test,oot}_ks/_auc + LIFT 18 列(「lift_points」默认 [0.01,0.05,0.1,0.9,0.95,0.99],top p% 坏率/整体坏率,k=max(1,ceil(p*n)))+ PSI 3 列(psi_train_test/psi_train_oot/psi_test_oot,train 分数等频「binning.psi_bins」箱边界套各群体逐箱计数)+ {train,test,oot}_shape/_rank 6 判断列(见「score 口径」)+ objective_value + overfit;KS/AUC/LIFT/PSI 统一在 score 上计算;分箱/分布明细表不入寻参信封,仅判断列入 trials;按目标值降序稳定排序
- oot 不参与寻参仅报告;oot 空集或标签单一类别 → oot 指标与含 oot 的 PSI 置 null + warning
- 产物:{run_id}_bayes_search.json,results={features, best_params(=首行参数列), trials, study{n_trials, objective, TPE_seed, best_trial_id, best_value}, warning?}

**SHAP贡献分析(shap_contrib_analysis,tools/shap_contrib.py,建模 Agent)**
- 候选:读贝叶斯寻参(bayes_search)信封 trials,复用 tools/common/eval_tables.py rank_trials(与超参挑选同 params_sort_rules,status 前置同口径)排序取 TOP「shap_top_n」(默认 20);排序 metric 缺失/null → business_error,口径同超参挑选
- 重训:逐 trial 口径与 bayes_search 完全一致(base_data 划分 random_state=trial 值、test 早停、best_iteration、参数别名/固定参数同),复用 bayes_search 训练函数,不重写训练逻辑
- SHAP:booster.predict(pred_contrib=True)(LightGBM 内置精确 TreeSHAP,零新增依赖),在 raw margin(log-odds)上计算;KS/AUC 为排序性指标,score 单调变换不影响归因结论;test/oot 两群体各算一次
- 漂移指标(逐特征,drift_table 行按 features 顺序):mean_shap_test/mean_shap_oot(带符号均值,方向)、mean_abs_shap_test/mean_abs_shap_oot;share=mean_abs_shap/Σmean_abs_shap(群体内);share_delta=|share_oot−share_test|∈[0,1];Σmean_abs_shap=0 → share/share_delta 置 null+warning
- 摘要 3 列(逐 trial):shap_max_drift_ratio=drift_table 最大 share_delta、shap_max_drift_feature=对应特征(并列按 features 顺序)、shap_mean_share_delta=drift_table share_delta 均值;供超参挑选 candidates 纯抽取
- cross_trial:跨 TOP trials 逐特征汇总 {feature, mean_share_delta, max_share_delta},按 mean_share_delta 降序、并列按 features 顺序;一致漂移特征=衰减根因候选
- llm_advice:本 Agent 读 drift_table/cross_trial 调 LLM 产文本调整建议,结构 {text, note:"仅参考建议，不构成决策"};数值禁止 LLM 推理产出(AGENTS.md 3.1 例外二)
- oot 空集或标签单一类别 → drift_table/摘要 3 列/cross_trial/llm_advice 置 null+warning,正常落库;无决策点,建议在超参挑选决策点由建模 Agent 随对比表呈现
- 产物:{run_id}_shap_contrib_analysis.json,results={shap_top_n, sort_rules, trials:[{trial_id, drift_table, shap_max_drift_ratio, shap_max_drift_feature, shap_mean_share_delta}], cross_trial, llm_advice, warning?};summary={n_trials_analyzed, top_drift_feature, max_share_delta}(取 cross_trial 首行,退化置 null)

**超参挑选(hyperparam_choose,建模 Agent,纯确定性不走 LLM)**
- 读贝叶斯寻参(bayes_search)信封 trials(扁平 dict 行)与 SHAP贡献分析(shap_contrib_analysis)信封,调 tools/common/eval_tables.py rank_trials(trials, params_sort_rules, top_n_trials):每行加 status 列(overfit=true→Fail 否则 Success),按「超参评价规则」加权排序取 TOP「top_n_trials」(默认 50)行;candidates=trials 全列纯抽取 + status + SHAP 漂移摘要 3 列(shap_max_drift_ratio/shap_max_drift_feature/shap_mean_share_delta,按 trial_id 匹配 shap 信封 trials 行;TOP shap_top_n 之外 trial 或 shap 退化 → 3 列 null),搜参时计算的所有指标(KS/AUC/LIFT/PSI/shape/rank/objective_value/overfit 等)全部呈现供用户挑选;排序逻辑不消费 shap 列
- 排序 metric 缺失/null → business_error 落 errors/(退出码 2);无硬淘汰、不出推荐理由
- 默认 chosen=排序第 1 名:chosen_params=该行参数列(search.search_space 键),trial_id=该行 trial_id,user_confirmed=false
- 决策点:用户指定一组或要求微调;确认写回沿用 scheduler paused 机制
- 产物:{run_id}_hyperparam_choose.json,{candidates, sort_rules, chosen_params, chosen_by: "user", trial_id, user_confirmed};summary={trial_id, n_candidates, n_fail}

**正式建模评估(model_train_eval,tools/model_train.py,建模 Agent)**
- 用超参挑选(hyperparam_choose)用户确认的参数(chosen_params,必含 random_state,缺失 → missing_param)训练;训练口径与贝叶斯寻参(bayes_search)完全一致:base_data 行 train_test_split(random_state=chosen_params 值)划 train/test,lgb.train 以 test 早停(「search.num_boost_round」「search.early_stopping_rounds」),best_iteration 预测概率转 score 算指标(见「score 口径」);参数别名/固定参数同 bayes_search;oot 仅报告
- 输入(裁决 2026-12-07 二轮):除 hyperparam_choose/final_var_select 信封与宽表连接(data_join)csv 外,新增 stat_wide_merge 信封 → 统计量宽表(common.stats_io.load_stat_wide,入模变量信息纯抽取用);config 新增「binning.dist_plot_bins」(默认 20,分布图直方图箱数)
- 训练后 booster.save_model 落 runs/{run_id}/models/{run_id}_model.txt(num_iteration=best_iteration),信封登记 model_path,交模型保存(model_save)登记保存校验
- 评估指标口径对齐 bayes_search trials 行(裁决 2026-12-04):importance_features(gain>0 变量个数)+ n_trees(=best_iteration)+ {train,test,oot}_ks/_auc + LIFT 18 列(「search.lift_points」)+ PSI 3 列(train 分数等频「binning.psi_bins」箱边界)+ {train,test,oot}_shape/_rank 6 判断列;KS/AUC/LIFT/PSI 统一在 score 上计算(见「score 口径」);无 trial_id/objective_value/overfit
- bin_tables{train,test,oot}:各群体 score 升序等频「binning.eval_bins」(默认 10)箱表(箱、区间、样本、坏数、坏率、累计占比、lift);distribution_stats:三群体分位数(q_low/q_high)/跨度/偏度/单一整数分最大堆积占比/shape 与 rank 标签(口径见「score 口径」);score_psi(base 全体分数 vs oot,base 分数等频「binning.psi_bins」箱)
- 模型效果表(裁决 2026-12-07,最终报告「模型效果」sheet 数据源,报告步零计算纯抽取):effect_overall=test+oot 合并一群体,字段 {total, bad, bad_rate, ks, auc, lift_*};effect_monthly=全量行(train+test+oot)按 data.month_col 分组,Total 行+逐月行(month 升序),字段=month+同 effect_overall;LIFT 分位点复用「search.lift_points」,单尾 k 口径同 trials(见「score 口径」),KS/AUC 传 −score;不放 importance_features/n_trees(模型级常量);计算向量化(一次全局排序+groupby 聚合),禁逐月循环切片重算;群体标签单一类别 → 该行 KS/AUC/LIFT 置 null,total/bad/bad_rate 正常输出;oot 空集 → effect_overall 退化为 test 群体;month 列缺失 → invalid_data(退出码 4)
- 模型稳定性月度 PSI(score_psi_monthly,裁决 2026-12-07 三轮扩列,最终报告「模型稳定性」sheet 数据源):全量行(train+test+oot)score 按 data.month_col 分组(month 升序);adjacent_month=上一月为 base 等频「binning.psi_bins」定边界套两群体,vs_first_month=首月为 base,vs_last_month=末月为 base;结构 {adjacent_month:[{base,test,base_sample,test_sample,psi}], vs_first_month:[…], vs_last_month:[…]},base=基准月,test=被比较月,base_sample/test_sample=对应月全量样本数;score 无空值不设 missing 箱;单月 → 三序列为空;口径对齐 PSI统计(psi_stats)逐对比较
- score 分布图数据(score_dist_plots,裁决 2026-12-07 三轮,最终报告「分布统计」sheet 4 图数据源):{total,train,test,oot} 各 {edges, counts, kde_x, kde_y};total=全量 train+test+oot score(图1 全群体 kde 叠加数据源,不受 oot_ok 影响);等宽「binning.dist_plot_bins」箱直方图(np.histogram 口径);kde=scipy gaussian_kde 在 [min,max] 100 点等距网格取值,kde_y 缩放至 counts 量纲(density×n×bin_width)供同轴展示;score 单一唯一值 → kde_x/kde_y 置 null,直方图正常;oot 空集/单类 → score_dist_plots.oot 置 null(对齐 distribution_stats)
- 入模变量信息(feature_info,裁决 2026-12-07 二轮,最终报告「入模变量信息」sheet 数据源):读统计量宽表按 features 取行;gain=booster.feature_importance('gain', iteration=best_it)(最终模型 gain,非 pre_model_importance 宽表 gain);rank=gain 降序名次,并列按 features 顺序;行按 rank 升序;字段 {rank, feature, gain, missing_rate, iv_total, iv_train_test, iv_oot, psi_train_test_vs_oot, iv_decay_rate};除 rank/feature/gain 外全部纯抽取统计量宽表,禁止重复计算,null 透传;特征行在宽表缺失 → invalid_data(退出码 4)
- oot 空集或标签单一类别 → oot 指标、含 oot 的 PSI、bin_tables.oot、distribution_stats.oot、score_psi、score_dist_plots.oot 置 null 附 warning,正常落库
- 产物:{run_id}_model_train_eval.json,{chosen_params, features, metrics, model_path, bin_tables, distribution_stats, score_psi, effect_overall, effect_monthly, score_psi_monthly, score_dist_plots, feature_info, warning?} + 模型文件 runs/{run_id}/models/{run_id}_model.txt;summary={oot_auc, oot_ks, score_psi, oot_rows}

**模型保存(model_save,tools/model_save.py,建模 Agent)——模型登记保存校验**
- 模型文件由正式建模评估(model_train_eval)训练后落盘,本步不重复保存,只做登记保存校验:读上游信封 model_path,校验文件存在 + lgb.Booster 可加载 + 特征名与指标终筛(final_var_select)selected 一致;任一失败 → business_error,hint 提示重跑 model_train_eval
- 产物:{run_id}_model_save.json,{model_path, summary};本步零 config 键