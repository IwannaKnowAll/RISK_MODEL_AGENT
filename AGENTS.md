# AGENTS.md — 风控建模 AGENT 指令文件(规则合同)

【文件定位】

本项目基于 Qwen-Agent 构建。本文件是项目级规则合同,只收可判定、可失败检查的条目;系统目标/非目标、角色拓扑、调用链与 WORKFLOW 见 项目文档.md;各 Agent 岗位手册(职责边界、步骤详细口径、算法公式、config 片段)见 AGENT/ 目录。

【单源矩阵】

任一主题只在「唯一事实源」一处定义,其余位置只引用、不复述;标注「同源,改则同改」的两处须同步修改。

| 主题 | 唯一事实源 | 其余位置 |
|---|---|---|
| 红线 3.1-3.7 | AGENTS | 只引用 |
| 命名注册表(19 步中英文名) | AGENTS 2.4 | 项目文档禁止另起中文名 |
| 信封 schema/status/退出码/run_id | AGENTS 4、5 | 只引用 |
| 缺工具协议 | AGENTS 6 | 只引用 |
| Git/测试/依赖 | AGENTS 7、8、9 | 只引用 |
| 目标与非目标、角色拓扑、调用链 | 项目文档【2】1 | AGENTS 压成一行引用 |
| WORKFLOW 顺序与每步输入/操作/输出 | 项目文档【2】2 | AGENTS 只留注册表 |
| 目录结构、config 键归属 | 项目文档 | 不重复 |
| 步骤详细口径、算法公式 | AGENT/*.md | 双方只引用 |

1. 执行架构与决策点

- 目标/非目标、角色拓扑、调用链:见 项目文档.md【2 系统架构】1
- 决策点必须经用户确认,交互契约:见 AGENT/main_agent.md「决策点结构化确认契约」

2. 命名事实源(步骤与产物唯一标识,不可违反)

- 2.1 每个步骤/产物有专属中文名 + 英文名,全流程唯一,注册表见下表;流程顺序事实源为项目文档「WORKFLOW」,全流程 = 执行 WORKFLOW 中的所有步骤
- 2.2 代码、文件名、信封 step 字段、上游依赖检索一律用英文名;回答用户 query 时用「中文名(英文名)」
- 2.3 artifact 命名「{run_id}_<英文名>.json」,禁止编号;步骤指代用名称检索,禁止「NN/第N步/编号最大」类表述
- 2.4 分析文件「{run_id}_analysis_<步骤英文名>.json」,不入 WORKFLOW、不作任何步骤的数据输入依赖;清洗替换确认、初筛阈值确认与终筛删除确认均以对应前置分析信封的 user_confirmed 作决策门控(决策门控非数据输入依赖,口径见 AGENT/analysis_agent.md「清洗前置分析」「初筛前置分析」「终筛前置分析」);前置分析为异步辅助:确认卡即时产出、分析后台执行、不经调度路由,决策门控语义不变(交互契约见 AGENT/main_agent.md「决策点结构化确认契约」)

  | 中文名 | 英文名 | 执行 Agent | 产物形态 |
  |---|---|---|---|
  | 数据窥探 | data_peek | 预处理 | artifact |
  | 列角色推断 | column_role_infer | 预处理(用户确认) | artifact |
  | 拼表前清洗 | pre_join_clean | 预处理(用户确认) | artifact + runs/{run_id}/data/{run_id}_X_Cleaned<file_key>.csv(逐 X 文件)、runs/{run_id}/data/{run_id}_Y_Cleaned.csv;失败信封落 runs/{run_id}/errors/;前置分析文件由分析 Agent 产出 |
  | 宽表连接 | data_join | 预处理 | artifact + runs/{run_id}/data/{run_id}_joined.csv |
  | 缺失单一值统计 | missing_single_stats | 统计 | artifact |
  | IV衰减率统计 | iv_decay_stats | 统计 | artifact |
  | PSI统计 | psi_stats | 统计 | artifact |
  | 统计量宽表合并 | stat_wide_merge | 统计 | artifact + runs/{run_id}/data/{run_id}_stat_wide.csv |
  | 规则初筛 | fst_var_select | 筛选(用户确认) | 不新增 artifact:kept/reason 写回宽表 csv,瀑布表写入 stat_wide_merge 信封;前置分析文件由分析 Agent 产出 |
  | 相关性聚簇 | correlation_cluster | 统计 | artifact(仅初筛存活指标) |
  | 预模型重要度 | pre_model_importance | 统计 | artifact(仅初筛存活指标) |
  | 统计量宽表补齐 | stat_wide_complete | 统计 | artifact:簇号/gain 并入宽表,被初筛剔除指标填 null |
  | 指标终筛 | final_var_select | 筛选(用户确认) | artifact;前置分析文件由分析 Agent 产出 |
  | 贝叶斯寻参 | bayes_search | 建模 | artifact |
  | SHAP贡献分析 | shap_contrib_analysis | 建模 | artifact |
  | 超参挑选 | hyperparam_choose | 建模(用户确认) | artifact |
  | 正式建模评估 | model_train_eval | 建模 | artifact |
  | 模型保存 | model_save | 建模 | artifact + runs/{run_id}/models/{run_id}_model.txt |
  | 最终报告 | final_report | 分析 | artifact + runs/{run_id}/reports/{run_id}_final_report.xlsx |

  > 本表「执行 Agent」列与 项目文档.md WORKFLOW「执行 Agent」列同源,改则同改。

2.5 通用工具事实源(不入 WORKFLOW)

- 所有 Agent 可根据语义理解调用,不固定于某 WORKFLOW、不作任何步骤的上游依赖;脚本位于 tools/common/**.py(通用工具目录)

  | 中文名 | 英文名 | 脚本 | 产物形态 |
  |---|---|---|---|
  | 文件清单 | list_files | tools/common/list_files.py | 不落库,仅文字输出(Markdown 表:文件名/层级/绝对路径) |

3. 绝对不可违反的规则

- 3.1 所有涉及数学计算的工作流，只有通过调用tools/下的函数产生的结果才是合法的，禁止模型通过推理产生结论。例外仅以下三处:
  - 例外一:分析 Agent 在最终报告(final_report)分析阶段、由用户请求驱动的临时分析——可新建 tools/ 函数承载计算,数值仍须出自 tools/;LLM 仅产出文本分析结论,结论不落库,输出固定标注「仅临时分析，结论仅作参考」
  - 例外二:SHAP贡献分析(shap_contrib_analysis)的 LLM 调整建议——数值仍须出自 tools/,LLM 仅产出文本调整建议,落库信封 llm_advice 字段,固定标注「仅参考建议，不构成决策」;口径见 AGENT/modeling_agent.md「SHAP贡献分析」
  - 例外三:清洗/初筛/终筛前置分析的 LLM 建议——数值仍须出自 tools/,LLM 仅产出文本建议 text:清洗(拼表前清洗 pre_join_clean 前置)另产逐列替换建议 suggested_clean(col 须属 feature 列,values 须属该列疑似特殊值候选与预设值并集),初筛(规则初筛 fst_var_select 前置)另产建议阈值 suggested_rules(exclude 级 value 取自敏感性候选),终筛(指标终筛 final_var_select 前置)另产建议删除指标 suggested_drop(须属初筛存活指标),落分析信封 llm_advice 字段,固定标注「仅参考建议，不构成决策」;口径见 AGENT/analysis_agent.md「清洗前置分析」「初筛前置分析」「终筛前置分析」
- 3.2 禁止模型在计算过程中自行构建轮子。缺工具或缺依赖时,停止并提示用户,不得现场编写替代计算代码(3.1 例外情形除外)
- 3.3 事实源中要求落库的中间过程必须以 JSON 格式持久化落库到 runs/{run_id}/artifacts/
- 3.4 代码迭代前必须通过迭代前检查;高危重构前必须完成 Git 备份(见「Git 版本管理规则」),检查或备份失败不得改码
- 3.5 阈值、筛选规则、列名、分箱参数一律从 config 读取(run 级 config,起 run 时由 default_config.json 复制,机制见 AGENT/preprocess_agent.md「步骤详细口径」),不得硬编码
- 3.6 每一步完成后先落库、再解读、再进入下一步
- 3.7 所有测试工作必须在沙箱中进行,不得直接在主分支上操作
4. 工具调用协议

- 4.1 统一 CLI 形式:「python tools/<tool>.py --config runs/<run_id>/config.json --run-id <run_id>」
- 4.2 工具按上游步骤英文名检索已存在 artifact 作为输入依赖,执行次序由项目文档 WORKFLOW 定义;自行写出本步 artifact;宽表连接(data_join)例外,读拼表前清洗(pre_join_clean)产出的清洗 csv 文件
- 4.3 工具 stdout 只打印一行 JSON 状态(含 out 路径与 summary),AGENT 解析该行判断成败
- 4.4 退出码:「0=成功」「2=业务失败(已落库)」「3=工具或依赖缺失」「4=数据规范校验失败」
- 4.5 function Agent 直返协议:工具 Agent 以 function 形式被主 Agent 调用、未起子进程而直接返回时(如缺参/非法参数拦截),返回单行 JSON「{out, status, summary, exit_code}」,与 4.3 工具状态行同构,exit_code 语义同 4.4;此类失败由 function Agent 自行调 tools/common/artifact.py write_artifact 落失败信封到 runs/{run_id}/errors/(协议 5.3),先落库再返回;主 Agent 只解析返回行判断成败,不重复落库

5. 产物落库协议

- 5.1 全部资源按 run 聚合在 runs/{run_id}/ 下(子目录 artifacts/、errors/、data/、models/、reports/、session/,run 级 config.json 居首层);成功信封落 runs/{run_id}/artifacts/,文件名「{run_id}_<步骤英文名>.json」(英文名以「命名事实源」注册表为准);路径唯一事实源 tools/common/paths.py,代码只引用不硬编码
- 5.2 统一信封字段:run_id、step(步骤英文名)、tool、timestamp、params、status、results、summary

```json
{
  "run_id": "20261122_143000",
  "step": "iv_decay_stats",
  "tool": "tools/iv_calc.py",
  "timestamp": "2026-11-22T14:31:02+08:00",
  "params": {"iv_init_bins": 100, "iv_max_bins": 6},
  "status": "success",
  "results": {},
  "summary": {"input_features": 320}
}
```

- step 字段一律用步骤英文名;params 只记录函数入参
- 5.3 status 取值:success / error / tool_missing / invalid_data;非 success 也必须完整落库并含 error 详情:error / tool_missing / invalid_data 时 results 置空、必含 error:{code, message, hint},hint 给出用户可执行的下一步(如安装命令);error.code 一律用字符串语义码,枚举:missing_param / invalid_param / business_error / invalid_data / tool_missing / unknown_error(数字语义仅用于退出码,见 4.4);失败信封统一落 runs/{run_id}/errors/{run_id}_<步骤英文名>.json,与成功信封目录 artifacts/ 分离
- 5.4 run_id 格式「YYYYMMDD_HHMMSS」,每次全流程开始时生成并告知用户

6. 缺工具处理协议

- 6.1 每步执行前检查:工具脚本文件存在 + 依赖 import 可成功(python -c 检查)
- 6.2 任一缺失:落库 status=「tool_missing」,停止流程,向用户输出:缺失项名称、所属步骤、安装命令(如「pip install optuna」)、待用户处理后再继续
- 6.3 严禁现场编写计算逻辑替代缺失工具(3.1 例外情形除外)

7. Git 版本管理规则

- 7.1 初始化(一次性):git init → 用户创建远程仓库并提供地址 → 写入 AGENTS.md 末尾 → git remote add origin <url> → 首次全量 push
- 7.2 分支策略:每个工具/迭代在 feature/<名称> 分支开发,小步提交不限次数,提交信息用 Conventional Commits(feat/fix/docs/refactor/test);测试通过后 squash merge 进 main2-min_finish(集成分支),一个迭代一条提交
- 7.3 迭代前检查:开始改码前确认工作区干净且已推送(git status);有未提交改动先提交推送再开工
- 7.4 高危备份:高危重构(改分箱算法、指标公式、调用/落库协议等)前,必须依次执行并全部成功:
  - git add -A
  - git commit -m "backup: V{N.n} <本次重构前状态说明>"
  - git tag V{N.n}
  - git push origin main2-min_finish --tags
- 7.5 push 失败:禁止修改任何代码,先解决推送问题
- 7.6 里程碑 tag:可用里程碑打语义化版本(V0.1 框架、V0.2 数据接入可用…),回滚与追溯看 tag
- 7.7 仅文档类修改(不改 tools/、config/、agents/)豁免高危备份,直接 docs 提交
- 7.8 .gitignore:runs/、data/(源输入区)、cache/、__pycache__/、*.log、.pytest_cache/、.DS_Store、workspace/(全局共享文件)、logs/、开发时参考/、文档包_L0_L1_L2.md(脚本生成物)

8. 测试方案

- 8.1 分层:
  - L1 工具单元测试(pytest + 金样本):tests/fixtures 存手工核算的小样本与期望值,断言工具输出与金样本一致,容差「1e-6」
    - 金样本示例:20 行 × 2 特征 × 3 非空箱 + 1 missing 箱,WOE/IV 用 Excel 按公式手算;PSI 用两群体 10 箱占比手算
    - 交叉基准:IV/PSI 结果与 toad 库对照;皮尔森与 scipy.stats.pearsonr 对照;AUC/KS 与 sklearn.roc_auc_score 对照
    - 分箱专项:等频边界正确性、卡方合并后箱数 ≤ iv_max_bins、missing 箱不参与合并且始终呈现、常量列/全空列退化处理
    - 边界用例:全缺失列、单一值列、单月数据、oot 为空集、标签全 0
  - L2 流程集成测试:1000 行合成数据(固定 seed,含 6 个月份,按 split_col 切分点可划出 base_data/test_data)端到端执行 WORKFLOW 中的所有步骤,断言应产出的 artifact 全部生成(以命名注册表为准)、信封 schema 合法、上下游特征数单调不增
  - L3 复现性测试:同 run 配置重跑两次,测试场景固定 TPE_seed 与超参数,贝叶斯寻参(bayes_search)best_params 一致;正式建模评估(model_train_eval)输出模型预测逐位一致
- 8.2 数据红线:测试只用合成/脱敏数据,tests/fixtures 纳入 git,真实业务数据禁止入库(.gitignore 排除 data/)。
- 8.3 运行约定:「pytest tests/ -q」为迭代改码后的最低门禁;L1 未过不得进入 L2。harness 评估层(tests/harness/)默认门禁跳过,HARNESS_EVAL=1 重跑(机制 tests/conftest.py,同源同改);评估证据归档 HARNESS评估/证据,迭代门禁不重跑评估场景。

9. 依赖环境

- 9.1 requirements.txt:pandas、numpy、scipy、scikit-learn、lightgbm、optuna、xlsxwriter、pytest、qwen-agent;测试对照依赖 toad(仅 dev)。
- 9.2 环境检查:每步执行前 AGENT 以「python -c "import <pkg>"」探测,缺失即按本文件「缺工具处理协议」走 tool_missing 提示,不自行安装、不自行实现替代计算。

---
远程仓库地址:「https://github.com/IwannaKnowAll/RISK_MODEL_AGENT.git」

启动命令:「python server.py」(Web 服务,固定 127.0.0.1:8003;对话需环境变量 DEEPSEEK_API_KEY)
