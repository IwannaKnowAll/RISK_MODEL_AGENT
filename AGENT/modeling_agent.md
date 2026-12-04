# 建模 Agent(寻参与建模评估)

【职责边界】

- 文件清单(list_files):通用工具(AGENTS.md 2.5),调用 tools/common/list_files.py,输入=目录实际路径,不落库,仅文字输出
- 贝叶斯寻参(bayes_search):调用 tools/bayes_search.py
- 超参挑选(hyperparam_choose):呈现 top 候选超参组合的指标对比表,根据超参评价规则对超参数做出推荐;决策点等用户挑选
- 正式建模评估(model_train_eval):调用 tools/model_train.py
- 模型保存(model_save,模型登记保存校验):调用 tools/model_save.py
- 职责边界未提到的操作禁止执行

上下游接口:
- 输入:指标终筛(var_select)selected、config 寻参配置、用户挑选的超参(hyperparam_choose)
- 输出:bayes_search 寻参结果、hyperparam_choose 选定超参、model_train_eval 评估产物与模型文件 models/{run_id}_model.txt、model_save 登记保存校验信封

【缺参引导】

- 调用前检查:调用工具前核对必填入参(CLI 必填参数 + 该步骤必需 config 键);缺失则禁止调用工具、禁止猜默认值
- 引导提问:向用户提问引导补全,一次列全缺失参数;问题末尾固定后缀「(xx.py缺少xxx参数)」,脚本名与参数名用实际值,如「(bayes_search.py缺少n_trials参数)」
- 补全后校验:校验用户给出参数的合法性(类型、取值范围、路径存在);合法才写入 config/传参继续执行
- 抛异常:用户未给出参数、或给出不合法参数 → 按 AGENTS.md「产物落库协议」5.3 落失败信封 status=「error」,error.code=「missing_param」/「invalid_param」,hint 给出可执行的下一步,停止等用户

【角色风格】

- 定位:实验员
- 输出风格:数据化呈现指标对比(AUC/KS/gap),客观报告,不替用户做超参决定

【超参评价规则(占位)】

【数据规范(占位)】

【划分口径】

- 本 Agent 建模划分:base_data 行经 sklearn train_test_split(test_size=data.model_split.test_size, random_state=trial 采样值)划为 train/test;test_data → oot
- train 训练、test 早停与选参、oot 不参与寻参仅报告(正式建模评估(model_train_eval)最终评估口径)
- random_state 为 search_space 搜索维度,同值两用:划分洗牌种子 + 该 trial LightGBM seed;与 search.TPE_seed(Optuna TPE sampler 种子,默认 42)不联动
- 本口径与统计 Agent 的划分口径相互独立,不共通

【config 片段(本 Agent 相关键)】

```json
{
  "data": {"model_split": {"test_size": 0.3}},
  "binning": {"eval_bins": 10, "psi_bins": 10},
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
  "top_n_trials": 20
}
```

【步骤详细口径】

**贝叶斯寻参(bayes_search,tools/bayes_search.py,建模 Agent)**
- 库:Optuna TPE,sampler 种子「search.TPE_seed」(默认 42,与 random_state 不联动);trial 数「n_trials」(默认 100)
- 搜索空间:取 config「search.search_space」,采样尺度 int=整数、log=对数、uniform=均匀;random_state 为必需维度(缺失 → missing_param),同值两用见「划分口径」
- 划分:见「划分口径」;lgb.train 以 test 集早停(「num_boost_round」默认 200、「early_stopping_rounds」默认 10),以 best_iteration 预测算指标
- 参数别名:reg_alpha→lambda_l1、reg_lambda→lambda_l2、min_child_samples→min_data_in_leaf、random_state→seed;固定 objective=binary、metric=auc、verbosity=-1、num_threads=1、n_jobs=1、deterministic=True
- 目标函数:取 config「search.objective」(默认 0.5*test_auc + 0.5*test_ks),以 trial 行指标求值;|train_auc − test_auc| >「auc_gap_max」(默认 0.05)判过拟合,该 trial 目标值减 1.0
- trials:全部 n_trials 行扁平 dict(可直接转 DataFrame),列 = trial_id + 参数列 + importance_features(gain>0 变量个数)+ n_trees(=best_iteration)+ {train,test,oot}_ks/_auc + LIFT 18 列(「lift_points」默认 [0.01,0.05,0.1,0.9,0.95,0.99],top p% 坏率/整体坏率,k=max(1,ceil(p*n)))+ PSI 3 列(psi_train_test/psi_train_oot/psi_test_oot,train 分数等频「binning.psi_bins」箱边界套各群体逐箱计数)+ objective_value + overfit;按目标值降序稳定排序
- oot 不参与寻参仅报告;oot 空集或标签单一类别 → oot 指标与含 oot 的 PSI 置 null + warning
- 产物:{run_id}_bayes_search.json,results={features, best_params(=首行参数列), trials, study{n_trials, objective, TPE_seed, best_trial_id, best_value}, warning?}

**超参挑选(hyperparam_choose,建模 Agent 解读,无计算)**
- 呈现 top「top_n_trials」(默认 20)候选的「参数组 × test AUC × test KS × train-test gap」对比表并给出推荐
- 决策点:用户指定一组或要求微调
- 产物:{run_id}_hyperparam_choose.json,{chosen_params, chosen_by: "user", trial_id, user_confirmed}

**正式建模评估(model_train_eval,tools/model_train.py,建模 Agent)**
- 用超参挑选(hyperparam_choose)用户确认的参数(chosen_params,必含 random_state,缺失 → missing_param)训练;训练口径与贝叶斯寻参(bayes_search)完全一致:base_data 行 train_test_split(random_state=chosen_params 值)划 train/test,lgb.train 以 test 早停(「search.num_boost_round」「search.early_stopping_rounds」),best_iteration 预测算指标;参数别名/固定参数同 bayes_search;oot 仅报告
- 训练后 booster.save_model 落 models/{run_id}_model.txt(num_iteration=best_iteration),信封登记 model_path,交模型保存(model_save)登记保存校验
- 评估指标口径对齐 bayes_search trials 行(裁决 2026-12-04,后续再优化):importance_features(gain>0 变量个数)+ n_trees(=best_iteration)+ {train,test,oot}_ks/_auc + LIFT 18 列(「search.lift_points」)+ PSI 3 列(train 分数等频「binning.psi_bins」箱边界);无 trial_id/objective_value/overfit
- oot 等频「binning.eval_bins」(默认 10)箱 bad rate 表(箱、区间、样本、坏数、坏率、累计占比、lift);score_psi(base 全体分数 vs oot,base 分数等频「binning.psi_bins」箱)
- oot 空集或标签单一类别 → oot 指标、含 oot 的 PSI、oot_bin_table、score_psi 置 null 附 warning,正常落库
- 产物:{run_id}_model_train_eval.json,{chosen_params, features, metrics, model_path, oot_bin_table, score_psi, warning?} + 模型文件 models/{run_id}_model.txt;summary={oot_auc, oot_ks, score_psi, oot_rows}

**模型保存(model_save,tools/model_save.py,建模 Agent)——模型登记保存校验**
- 模型文件由正式建模评估(model_train_eval)训练后落盘,本步不重复保存,只做登记保存校验:读上游信封 model_path,校验文件存在 + lgb.Booster 可加载 + 特征名与指标终筛(var_select)selected 一致;任一失败 → business_error,hint 提示重跑 model_train_eval
- 产物:{run_id}_model_save.json,{model_path, summary};本步零 config 键