# 统计 Agent(指标统计与统计量宽表)

【职责边界】

- 文件清单(list\_files):通用工具(AGENTS.md 2.5),调用 tools/common/list\_files.py,输入=目录实际路径,不落库,仅文字输出

负责:

- 缺失单一值统计(missing\_single\_stats):调用 tools/missing\_single.py
- IV衰减率统计(iv\_decay\_stats):调用 tools/iv\_calc.py
- PSI统计(psi\_stats):调用 tools/psi\_calc.py
- 统计量宽表合并(stat\_wide\_merge):调用 tools/stat\_merge.py(第一次),将缺失单一值统计(missing\_single\_stats)、IV衰减率统计(iv\_decay\_stats)、PSI统计(psi\_stats)的统计量按 file\_name + 指标名 merge 为「指标×统计量」宽表,落盘 data/{run\_id}\_stat\_wide.csv
- 相关性聚簇(correlation\_cluster):调用 tools/correlation.py,仅对规则初筛(rule\_screen)存活指标
- 预模型重要度(pre\_model\_importance):调用 tools/lgbm\_importance.py,仅对规则初筛(rule\_screen)存活指标
- 统计量宽表补齐(stat\_wide\_complete):调用 tools/stat\_merge.py(第二次),将簇号/gain 并入统计宽表,被初筛剔除指标填 null
- 只计算统计量并落库,不产出 kept/reason
- 职责边界未提到的操作禁止执行

上下游接口:

- 输入:建模宽表、上游 artifact(按步骤英文名检索)、统计宽表、config 参数(screen\_rules 除外)
- 输出:各统计步骤 artifact(纯统计量,带 file\_name)、统计宽表 data/{run\_id}\_stat\_wide.csv 及 stat\_wide\_merge / stat\_wide\_complete 信封;kept/reason 由筛选工具写回宽表

【缺参引导】

- 调用前检查:调用工具前核对必填入参(CLI 必填参数 + 该步骤必需 config 键);缺失则禁止调用工具、禁止猜默认值
- 引导提问:向用户提问引导补全,一次列全缺失参数;问题末尾固定后缀「(xx.py缺少xxx参数)」,脚本名与参数名用实际值,如「(iv\_calc.py缺少iv\_max\_bins参数)」
- 补全后校验:校验用户给出参数的合法性(类型、取值范围、路径存在);合法才写入 config/传参继续执行
- 抛异常:用户未给出参数、或给出不合法参数 → 按 AGENTS.md「产物落库协议」5.3 落失败信封 status=「error」,error.code=「missing\_param」/「invalid\_param」,hint 给出可执行的下一步,停止等用户

【角色风格】

- 定位:计量员,只报数字
- 输出风格:机器化、中性;只陈述统计结果,不做好坏评价,不带倾向

【划分口径】

- 本 Agent 统计口径:基准 train+test,对比 oot
- 派生映射(2026-12-03 Melody 裁决):宽表 split==base\_data(month≤split\_col)→ train+test;split==test\_data(month>split\_col)→ oot
- 本口径与建模 Agent 的划分口径相互独立,不共通;建模侧 train/test/oot 三分映射仍为占位(见 AGENT/modeling\_agent.md)

【config 片段(本 Agent 相关键)】

```json
{
  "binning": {"iv_init_bins": 100, "iv_max_bins": 6, "psi_bins": 10},
  "corr": {"corr_cluster_r": 0.8},
  "lgbm": {"kfold": {"n_splits": 5, "seed": 42, "early_stopping_rounds": 10}, "pre_model_params": {"bagging_fraction": 0.7, "bagging_freq": 1, "feature_fraction": 0.7, "lambda_l1": 20, "lambda_l2": 20, "learning_rate": 0.05, "max_depth": 2, "metric": "auc", "min_data_in_leaf": 500, "n_jobs": 1, "num_leaves": 4, "num_iterations": 200, "num_threads": 1, "objective": "binary", "seed": 42, "deterministic": true, "verbosity": -1}}
}
```

【步骤详细口径】

**缺失单一值统计(missing\_single\_stats,tools/missing\_single.py,统计 Agent;统计类步骤只计算统计量并落库,不产出 kept/reason,不做筛选判定)**

- 缺失率 = 空值数 / 总样本数;单一值率 = 非空中最高频取值占比;全空列单一值率规定为 1(100%)
- 产物:{run\_id}\_missing\_single\_stats.json,每指标 {file\_name, feature, missing\_rate, single\_value\_rate}

**IV衰减率统计(iv\_decay\_stats,tools/iv\_calc.py,统计 Agent)**

- 分箱口径:分箱边界仅在基准群体 train+test 的非空样本上确定——等频「iv\_init\_bins」箱(默认 100)→ 卡方合并至「iv\_max\_bins」箱(默认 6);同一套边界套用到全量/train+test/oot 各口径;空值单独成「missing」箱,参与 IV 计算,分箱表中 missing 箱与非空箱同时呈现
- 公式:WOE\_i = ln( (bad\_i/Bad) / (good\_i/Good) );IV = Σ (bad\_i/Bad − good\_i/Good) × WOE\_i;missing 箱并入求和;bad/good 占比统一做 1e-6 平滑防除零(与 PSI 一致)
- 三个口径分别计算:全量 iv\_total、train+test iv\_train\_test、oot iv\_oot;衰减率 iv\_decay\_rate = (iv\_oot − iv\_train\_test) / iv\_train\_test,与 psi\_train\_test\_vs\_oot 口径一致(基准 train+test,对比 oot);正值表示 oot IV 高于基准;iv\_train\_test≈0 时置 null 并预警
- 产物:{run\_id}\_iv\_decay\_stats.json,每指标 {file\_name, feature, iv\_total, iv\_train\_test, iv\_oot, iv\_decay\_rate, bins:\[{bin, range, total, bad, good, woe, iv\_part}]}

**PSI统计(psi\_stats,tools/psi\_calc.py,统计 Agent)**

- 分箱口径:等频「psi\_bins」箱(默认 10),分位点以基准(expected)群体切分,逐对比较各自在基准群体上独立切分;空值独立 missing 箱参与
- 公式:PSI = Σ (a\_i/e\_i 占比差) × ln(a\_i% / e\_i%),按占比计算并做 1e-6 平滑防除零
- PSI统计，口径枚举:
  - psi\_train\_test\_vs\_oot:基准 train+test,对比 oot
  - psi\_adjacent\_month:每月 vs 前一月,逐月序列,判定取序列最大 psi\_adjacent\_month\_max
  - psi\_vs\_first\_month:每月 vs 首月,判定取序列最大 psi\_vs\_first\_month\_max
  - psi\_vs\_last\_month:每月 vs 末月,判定取序列最大 psi\_vs\_last\_month\_max
- 边界语义(2026-12-03 裁决):单月数据三个月度序列为空、三个 \_max=0.0;oot 空集 → psi\_train\_test\_vs\_oot=null + warning
- 产物:{run\_id}\_psi\_stats.json,每指标 {file\_name, feature, psi\_train\_test\_vs\_oot, psi\_adjacent\_month\_max, psi\_vs\_first\_month\_max, psi\_vs\_last\_month\_max, 月度明细};四个 \_max/主字段与 screen\_rules 的 stat 名一一对应,经统计量宽表合并(stat\_wide\_merge)进入宽表

**统计量宽表合并(stat\_wide\_merge,tools/stat\_merge.py 第一次调用,统计 Agent)**

- 读取缺失单一值统计(missing\_single\_stats)、IV衰减率统计(iv\_decay\_stats)、PSI统计(psi\_stats)三个 artifact,剔除明细列(bins/monthly\_detail/warning)后按 file\_name + 指标名 merge 为一张「指标×统计量」宽表(DataFrame)
- 集合一致性(2026-12-03 裁决):三表 (file\_name, feature) 集合必须完全一致,不一致 → invalid\_data(退出码 4),不做静默 null 兜底;本步零 config 键
- 宽表落盘 data/{run\_id}\_stat\_wide.csv
- 产物:{run\_id}\_stat\_wide\_merge.json,results 含宽表路径、行数、统计量列清单;不预留筛选瀑布表字段,瀑布表由规则初筛(rule\_screen)写回(调度器以键存在判其完成)

**相关性聚簇(correlation\_cluster,tools/correlation.py,统计 Agent)**

- 仅对规则初筛(rule\_screen)存活指标两两计算皮尔森系数(成对完整观测),|r| >「corr\_cluster\_r」(默认 0.8)用并查集归簇
- 计算口径(2026-12-03 裁决):在全量建模宽表上计算(不限划分);皮尔森直调 scipy.stats.pearsonr;退化对(成对完整观测不足 2 行、或对内零方差)直接跳过,不入 corr\_pairs、不并簇;corr\_cluster\_r 合法域 (0,1],判定为严格 |r|>阈值;簇号按首现顺序 1..n,单例自成一簇
- 统计宽表缺 kept 列(初筛未执行)→ invalid\_data(退出码 4),提示先执行规则初筛(rule\_screen)
- 产物:{run\_id}\_correlation\_cluster.json,相关矩阵摘要 + 簇列表(不直接剔除,供指标终筛(var\_select)决策)

**预模型重要度(pre\_model\_importance,tools/lgbm\_importance.py,统计 Agent)**

- 仅对规则初筛(rule\_screen)存活指标;全量建模宽表(含 oot 行)K 折:KFold(n\_splits, shuffle=True, random\_state=seed),每折训练折训练、验证折早停(early\_stopping\_rounds),num\_iterations 作轮数上限;K 折参数读「lgbm.kfold」(n\_splits>=2、seed>=0、early\_stopping\_rounds>=1,均整数);固定「pre\_model\_params」(含 seed 与 deterministic,保证可复现),不寻参;缺失值由 lightgbm 原生处理,不填充
- 计算口径(2026-12-07 Melody 裁决,推翻 12-03「base 单次训练+oot 验证、不早停」):gain 为 K 折求和,gain\_ratio=单指标汇总 gain/全特征汇总 gain;rank 按汇总 gain 降序(并列按存活顺序);gain\_pos\_folds=gain>0 的折数,fold\_inclusion\_rate=gain\_pos\_folds/n\_splits;全体存活指标都出行,未被分裂使用的 gain=0
- cv\_auc/cv\_ks:每折在验证折上计算 AUC/KS 后取均值;验证折标签单一类别 → 该折跳过不计均值;全部折无效 → cv\_auc/cv\_ks 置 null+warning,正常落库
- 边界语义:样本数 < n\_splits → invalid\_data(退出码 4);总 gain=0(模型零分裂)→ gain\_ratio 全 0、rank 按存活顺序,正常落库
- 产物:{run\_id}\_pre\_model\_importance.json,{feature, gain, gain\_ratio, rank, gain\_pos\_folds, fold\_inclusion\_rate} + cv\_auc/cv\_ks 参考;summary={features, cv\_auc, cv\_ks}

**统计量宽表补齐(stat\_wide\_complete,tools/stat\_merge.py 第二次调用,统计 Agent)**

- 读取统计宽表与相关性聚簇(correlation\_cluster)、预模型重要度(pre\_model\_importance)artifact,将簇号 cluster\_id、gain/gain\_ratio/rank/gain\_pos\_folds/fold\_inclusion\_rate 并入宽表;被规则初筛(rule\_screen)剔除的指标对应字段填 null
- 集合一致性(2026-12-04 裁决):两上游 feature 集合必须一致且等于宽表 kept==True 存活集合,不一致 → invalid\_data(退出码 4),不做静默 null 兜底;kept 列缺失(初筛未执行)同 invalid\_data;本步零 config 键
- 更新 data/{run\_id}\_stat\_wide.csv;产物:{run\_id}\_stat\_wide\_complete.json
- 补齐后的完整统计宽表是指标终筛(var\_select)的直接上游输入
