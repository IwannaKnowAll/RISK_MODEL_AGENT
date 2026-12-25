# 预处理 Agent(数据接入)

【职责边界】

- 文件清单(list_files):调用 tools/common/list_files.py(通用工具,所有 Agent 可语义调用,见 AGENTS.md 2.5);输入=目录实际路径,递归列出全部文件(含子目录),输出三列 Markdown 表(文件名/层级/绝对路径);不落库,仅文字输出;辅助步骤,不入 WORKFLOW、不作任何步骤上游依赖
- 数据窥探(data_peek):调用 tools/csv_peek.py;input 收单路径或路径列表,多文件批量一次执行,结果按 file_key 合并进同一信封;非法文件逐条记 summary.failed(部分成功,信封仍 success),整批全失败则该步失败
- 列角色推断(column_role_infer):必须环节,不提供跳过选项;单一决策卡(角色 + 连接键 + 新列名合并一张卡,无独立映射卡);8 值封闭枚举:索引 test_id / 身份证 id_number / 日期 ds / 手机号 mobile / 标签 target / 月份 month / 指标 feature / 无关 exclude;exclude 禁止 LLM 推断,仅用户下拉选择;双通路——通路1 预处理 Agent 内部 LLM 语义推断(默认,基于原始列名 + 跨 run 历史确认记录参考,预填进可编辑确认卡),通路2 用户人工指定(mode=manual 空表,搜索/规则筛选批量归入角色),两通路可组合;LLM 判不出的列兜底:data_X → feature,data_Y → target;data_X 中字典不存在的列标 feature+suspect=true(疑似无关,置顶提示);用户确认后由新列名生成 column_mapping,写入 run 级 config 并落库。本步骤无计算(LLM 仅做语义归属,禁止数值计算)
- 拼表前清洗(pre_join_clean):调用 tools/data_clean.py;决策点单卡(逐列确认替换值,支持规则级搜索+批量归入,类似角色卡);先执行列名映射(config data.column_mapping);仅对【指标】列按 config data.clean_rules(指标级精确列名匹配)执行特殊值替换(fill=null 转 np.nan,可自定义数值);规则由清洗前置分析按 clean_presets 展开预填,用户确认后 server 写 run 级 config,后续流程直接调用无需重复输入;ds 日期列转 %Y%m%d;决策门控=分析信封 {run_id}_analysis_pre_join_clean.json 的 user_confirmed(口径见 AGENT/analysis_agent.md「清洗前置分析」);月份派生与单次写入口径见本文件「步骤详细口径」拼表前清洗(pre_join_clean)。成功产 artifact {run_id}_pre_join_clean.json(清洗摘要写入信封 results),清洗结果写 runs/{run_id}/data/{run_id}_X_Cleaned<file_key>.csv(X 多文件时逐文件产出)与 runs/{run_id}/data/{run_id}_Y_Cleaned.csv;失败信封落 errors/(AGENTS.md「产物落库协议」5.3)
- 宽表连接(data_join):调用 tools/data_join.py,读取拼表前清洗(pre_join_clean)产出的清洗 csv 文件;连接键来自角色卡连接键标记(join_key):X join X 键将各 data_X 顺序累积 inner join(基文件=可用 x 键最多的 X,每步连接键=该文件可用键与累积宽表已有键的交集,允许部分键文件),Y join X 键再以 data_Y 为基表连接;正式连接前先执行快速预检(--precheck,与正式连接同顺序同每步键集算匹配率),异常先提示不进入正式连接;键缺失、键交集为空、重复匹配或非法角色作键 → 报错提示用户回角色卡改标后重跑,禁止 Agent 推理 join key 候选;按 config split_col 整型切分点与 month_col 派生划分(month <= 切分点 → base_data,month > 切分点 → test_data);清洗摘要见拼表前清洗(pre_join_clean)产物
- 呈现数据体检摘要(行数、base_data/test_data 样本量、各月样本量、坏率)
- 职责边界未提到的操作禁止执行

上下游接口:
- 输入:用户提供的三类数据文件(字典 dict_file、多个 data_X、单个 data_Y)、config、用户对列名映射与列角色的确认、用户对清洗替换值的确认
- 输出:产物 data_peek、column_role_infer(用户确认后)、pre_join_clean(含清洗摘要)、data_join、建模宽表 runs/{run_id}/data/{run_id}_joined.csv;清洗文件 runs/{run_id}/data/{run_id}_X_Cleaned<file_key>.csv / runs/{run_id}/data/{run_id}_Y_Cleaned.csv

【缺参引导】

- 调用前检查:调用工具前核对必填入参(CLI 必填参数 + 该步骤必需 config 键);缺失则禁止调用工具、禁止猜默认值
- 引导提问:向用户提问引导补全,一次列全缺失参数;问题末尾固定后缀「(xx.py缺少xxx参数)」,脚本名与参数名用实际值,如「(csv_peek.py缺少input参数)」
- 补全后校验:校验用户给出参数的合法性(类型、取值范围、路径存在);合法才写入 config/传参继续执行
- 抛异常:用户未给出参数、或给出不合法参数 → 按 AGENTS.md「产物落库协议」5.3 落失败信封 status=「error」,error.code=「missing_param」/「invalid_param」,hint 给出可执行的下一步,停止等用户

【角色风格】

- 定位:数据管家,严谨逐列核对
- 输出风格:表格化呈现列角色推断表,每条推断附依据;只谈数据接入,不发表建模意见

【数据规范】

1. 三类输入文件(路径与列名在 config 指定):
- 指标字典 dict_file(CSV,可选):含「指标名列」「中文含义列」两列,实际列名由用户指定。用途:全流程展示中文含义 + 校验——data_X 中未出现在字典的列自动标记「疑似无关列」,供列角色推断参考。dict_name_col/dict_desc_col 未配置(null)视为无字典,跳过字典校验与疑似无关标记;配置了列名则 dict_file 必须存在且含该两列
- 指标文件 data_X(仅 CSV,支持多个):config data.data_x 为文件路径列表;每文件一行一个样本
- 标签文件 data_Y(仅 CSV,仅一个):含关联键、标签列、月份列

2. 新列名规则(column_role_infer 角色卡「新列名」列):
- 规范名仅 5 个:test_id(索引)/ id_number(身份证)/ mobile(手机号)/ ds(日期)/ month(月份);代码与 config 用英文名,回答用户用「中文名(英文名)」
- 角色为 test_id/id_number/ds/mobile/target/month 六角色时,新列名锁定为 {ROLE}_COL 全大写(如 TEST_ID_COL/TARGET_COL,不可编辑);feature/exclude 默认原始列名,用户可自定义(含冲突后缀);无「新名须原列名前缀」约束
- 约束:每个文件(含 data_Y)的 test_id/id_number/mobile/ds 角色列均可缺失,但不可四者同时缺失;校验失败 → 提示用户补列或终止
- month 仅 data_Y 适用(月份唯一来源);data_X 中的月份类列兜底 feature
- 映射持久化:确认时由新列名 ≠ 原始列名的行按 file_key 分组生成 config data.column_mapping,结构 {file_key: {原始列名: 新列名}};拼表前清洗(pre_join_clean)直接读取执行,无需重复输入;确认时同步写回 target_col/month_col(取对应角色行锁定新列名)与 ds_cols(ds 行新列名汇总);无 month 角色且 Y 恰一条 ds 行时确认写回 month_derive_from=该行新列名(供拼表前清洗派生月份,见「步骤详细口径」月份派生);month_derive_from 非空时按 column_mapping 重映射为改名后列名

3. 同名指标冲突(多 data_X):
- 非关联键的指标列在不同 data_X 间同名 → 列出冲突列与所属文件,转交用户:标注后缀或终止(status=「invalid_data」)
- 用户标注的后缀并入 column_mapping 持久化(如「f001」→「f001_a」),column_role_infer 产物记录处理依据

4. 列角色(column_role_infer,8 值封闭枚举):

| 枚举值 | 中文名 | 出现文件 | 确认后 config 落点 | LLM 可否推断 / 判定依据(无计算,仅 peek/字典/config/历史记录比对) |
|---|---|---|---|---|
| test_id | 索引 | X / Y | id_cols | 可;字段名语义(如 cust_no/uid)+ 跨 run 历史确认记录 |
| id_number | 身份证 | X / Y | id_cols | 可;同上,身份证语义 |
| ds | 日期 | X / Y | ds_cols | 可;dtype 日期或列名含 date/日期/时间 |
| mobile | 手机号 | X / Y | id_cols | 可;同上,手机号语义 |
| target | 标签 | 仅 Y | target_col | 可;命中 config target_col;preview 取值仅 0/1 |
| month | 月份 | 仅 Y | month_col | 可;命中 config month_col;int 形如 %Y%m |
| feature | 指标 | 仅 X | feature_cols(null=剩余全量) | 可;列名存在于指标字典;兜底——data_X 判不出的列一律 feature |
| exclude | 无关 | X / Y | exclude_cols | 禁止 LLM 推断,仅用户下拉选择 |

- 连接键标记 join_key:枚举 not_key(默认)/ x_join_x / y_join_x / x_join_x+y_join_x(组合);x_join_x=各 data_X 之间按该键相互连接,y_join_x=data_Y 与 data_X 按该键连接;仅 test_id/id_number/mobile/ds 角色可标连接键,target/month/feature/exclude 强制 not_key,传入连接键报错
- 每列记录字段:file_key(所属文件)、column(原始列名)、role(枚举值,单值字符串)、join_key(连接键枚举组合)、new_name(新列名,非 feature/exclude 角色锁定 {ROLE}_COL 大写)、suspect(疑似无关标记)、basis(推断依据)、source(inferred / user_modified);suspect/basis 落信封供追溯,前端不展示
- LLM 推断参考:字段名 + 跨 run 历史确认记录(扫 artifacts/*/*_column_role_infer.json 取 user_confirmed=true,run_id 倒序,原始列名→role/新列名,仅取新 8 值行);确定性覆盖优先级:列名命中规范名→角色 > config target_col/month_col 命中 > data_X 字典成员→feature > LLM;LLM 输出非法/缺失/data_X 判不出 → feature,data_Y 判不出 → target;LLM 禁止输出 exclude
- 疑似无关列:data_X 中字典不存在的列 → feature + suspect=true,确认表置顶重点提示,用户可下拉改 exclude;未配置字典时不做疑似无关标记(suspect 恒 false)
- 确认时校验:target 在 data_Y 中恰好 1 列;month 在 data_Y 中至多 1 列,为 0 时须日期(ds)恰好 1 列(供派生月份,多余日期列改标 exclude)且无列映射为 month(防派生列撞名);每文件 test_id/id_number/mobile/ds 至少其一;y_join_x 键 ≥1 且存在于 data_Y 并存在于至少一个 data_X(并集覆盖即可,合并后宽表存在性由宽表连接(data_join)兜底校验);每个 x_join_x 键存在于至少一个 data_X,且每个 data_X 至少有 1 个可用 x_join_x 键(允许部分键文件);feature 仅 data_X;映射后列名重复/跨 data_X 同名指标冲突校验沿用「数据规范」3
- 决策点:用户逐一确认或改标(角色/连接键/新列名同卡编辑),确认后生成 column_mapping 写入 config 并落库

5. data_Y 必含列与划分口径(实际列名由用户指定,规范名写入 config):
- 标签列 target:「0=好客户, 1=坏客户」
- 月份列 month_col:格式「%Y%m」整型;data_Y 自带 month 列时以其为来源;无 month 列时由拼表前清洗(pre_join_clean)从 Y 唯一日期(ds)列派生 month 列(%Y%m 整型,如 202403),config 记 month_col="month"、month_derive_from="ds";用于划分与 PSI 月度监控
- 划分:config「split_col」固定只能输入一个整型切分点(如 202601);month <= 切分点的样本为 base_data(基准 data),month > 切分点的样本为 test_data(对比 data);划分由宽表连接(data_join)派生写入宽表 split 列;train/test/oot 与 base_data/test_data 的派生映射待定义(见 todo_list.md)

6. 连接:先各 data_X 之间按 x_join_x_keys 顺序累积 inner join——基文件取可用 x_join_x 键最多的 data_X(并列按 config data.data_x 登记顺序取先),其余 data_X 按登记顺序逐个接入,每步连接键=该文件可用 x 键与累积宽表已有 x 键的交集(允许部分键文件,如某 X 仅有 test_id+mobile),交集为空 → invalid_data;再以 data_Y 为基表按 y_join_x_keys 连接为一张建模宽表;复合键(多列)按列列表 merge,不做字符串拼接,不做键值归一化。连接必须在所有统计量计算之前完成;此后全部工具只读宽表,不再触碰原始文件。连接键来自用户确认的连接键标记:每个 x_join_x 键存在于至少一个 data_X 且每个 data_X 至少有 1 个可用 x 键,y_join_x 键 ≥1 且存在于 data_Y 并存在于至少一个 data_X(合并后宽表存在性由工具兜底校验);target/month/feature/exclude 角色列作键 → 报错信封(含列名与角色)。重复匹配校验:各 data_X 按其可用 x 键子集查重复,data_Y 与合并后宽表按 y_join_x_keys 查重复。快速预检(--precheck)一律只预检不进正式连接(含单 X、全匹配情形):按正式连接同一顺序、同一每步键集逐步算匹配率,一律落信封 phase=precheck_pending,不落 csv、不做 Y 正式合并校验;报告由 build_precheck_report 产出(与拼表前预检 role_precheck 共享单源):files 文件清单(rows/cols/可用键子集/连接顺序,X 按连接序 1 起、Y 末位)、x_join_steps 含基表全量 X 连接步(每步含累积宽表 wide_rows/wide_cols)、y_match Y left join 匹配率与最终宽表 shape(实际 merge 取 shape 不落地);是否正式连接由用户裁决(决策点,不设硬阈值;用户回角色卡改标重跑,或对话明确继续后 force 跳过预检正式连接)。键缺失、键交集为空或重复匹配 → status=「invalid_data」,展示异常详情,提示用户回角色卡改标后重跑,禁止 Agent 推理 join key 候选。正式连接逐文件展示行数、未匹配行数、匹配率与该步实际连接键;匹配率<100% → 展示行数差与缺失行数占比,提示「请检查关联键」,转交用户判断是否继续(决策点,不设硬阈值、不写 config)

7. 数据体检(加载后强制,含在 join 产物中):行数、base_data/test_data 样本量、各月样本量、坏率;标签取值非 0/1 → 数据校验失败(退出码 4)终止

【config 片段(本 Agent 相关键)】

```json
{
  "data": {
    "dict_file": "data/dict.csv",
    "data_x": ["data/data_x_1.csv", "data/data_x_2.csv"],
    "data_y": "data/data_y.csv",
    "column_mapping": {},
    "x_join_x_keys": ["test_id"],
    "y_join_x_keys": ["test_id", "ds"],
    "target_col": "target",
    "split_col": 202601,
    "month_col": "month",
    "id_cols": ["test_id"],
    "exclude_cols": null,
    "feature_cols": null,
    "clean_rules": [
      {"file_key": "data_x_1", "col": "f001", "values": [-999, -1111], "fill": null}
    ],
    "clean_presets": [
      {"col_pattern": "f0", "values": [-999, -1111]},
      {"col_pattern": "score", "values": [0]}
    ],
    "ds_cols": []
  },
  "peek_rows": 5,
  "prompts": {"column_role_infer": "<列角色推断 prompt 模板,占位符 {peek}/{dict}/{history}/{x_keys}/{y_keys}/{pending},事实源 config/default_config.json>"}
}
```

- data.clean_rules:指标级替换规则 [{file_key,col,values,fill}],col=映射后列名精确匹配,values=待替换值列表(允许空=该列不清洗),fill=null 转 nan/数值=自定义替换值;清洗确认时由 server 整体替换写入 run 级 config。data.clean_presets:预设规则 [{col_pattern,values}](col_pattern 列名子串匹配),仅供清洗前置分析预填展开,不直接执行
- prompts.column_role_infer:run 级 prompt 模板(起 run 随复制机制进 run config,便于续跑与回调);占位符由预处理 Agent 填充,LLM 只输出 file_key/column/role/basis 四键 JSON 数组,new_name/join_key 由确定性规则生成

【步骤详细口径】

**数据窥探(data_peek,tools/csv_peek.py,预处理 Agent)**
- 单文件剖析:只读前「peek_rows」行(默认 5,用 nrows 限内存)+ 完整列名 + 各列 dtype(样本推断)
- 总行数:只读最窄列(usecols)计数
- 文件体积直接取磁盘 stat,不读数据;全量内存按固定公式预估:n_rows×(8+Σ列宽),bool=1、数值/日期=itemsize、object/str=8+49+样本平均串长(四舍五入取整,单值预估);单位自适应 B/KB/MB/GB,信封同存原始字节与可读串
- 调用接口:--input 收一个或多个路径(nargs+),收任意 CSV 路径;整批全失败抛首个错误——文件缺失 → status=「error」(退出码 2),类型不支持/空文件 → 「invalid_data」(退出码 4)
- 批量部分成功:合法文件照常合并入信封,非法文件逐条记 summary.failed=[{path,message,hint}],信封仍 success;summary 另含 files(信封总文件数)/peeked(本批成功 file_key)/逐文件 n_rows/columns/file_size/mem_estimate 映射
- Agent 接线:preprocess_agent(step=data_peek) 必传 input=文件实际路径(单个路径字符串或路径列表,用户在对话中提供),直传 --input 多值,多文件批量一次执行
- 信封合并:按 file_key(文件名去扩展名)合并 results 进同一 {run_id}_data_peek.json,同文件重跑覆盖更新;失败信封落 runs/{run_id}/errors/{run_id}_data_peek.json
- 产物:{run_id}_data_peek.json

**列角色推断(column_role_infer,预处理 Agent,无计算)**
- 必须环节,不提供跳过选项;输入:数据窥探(data_peek)信封 + 指标字典 + config + 跨 run 历史确认记录
- 输入登记:首调必传 data_y(标签文件 file_key),可选 data_x(指标文件 file_key 列表,默认 peek 信封其余文件);按 peek 信封路径回写 run 级 config data.data_x/data_y;未传且 config 未登记 → missing_param 引导提问(列已窥探 file_key)
- 角色推断(双通路,基于原始列名):通路1(默认)预处理 Agent 内部 LLM 先分析总结列名规则(前缀类/包含类/语义类),按字段名语义 + 字典含义 + peek 预览 + config 比对 + 历史确认记录将每列归属 8 值枚举(见「数据规范」4,禁止输出 exclude),每条附 basis;通路2 mode=manual 产空角色表(role=null 待填),用户搜索/规则筛选(前缀/包含子串批量命中)勾选后批量归入角色;通路1 结果预填进可编辑确认卡,用户可再按通路2 调整补填;用户明确「我自己填」时仅走通路2;无论哪条通路最终产物一致
- 历史确认记录:扫 artifacts/*/*_column_role_infer.json(排除当前 run 子目录)取 user_confirmed=true,run_id 倒序,建原始列名→role/新列名参考表(仅取新 8 值行,旧枚举行忽略),注入 LLM prompt 作推断参考
- 兜底与覆盖:确定性覆盖优先级=列名命中规范名→角色 > config target_col/month_col 命中 > data_X 字典成员→feature > LLM;LLM 非法/缺失/X 判不出 → feature,Y 判不出 → target;config id_cols/连接键命中仅作 prompt 参考,不硬覆盖
- 疑似无关列:data_X 中字典不存在的列标 feature+suspect=true,确认表置顶;用户可下拉改 exclude
- 决策点(单卡):角色卡五列=所属文件/原始列名/角色/连接键/新列名;角色 8 值单选下拉(显示「中文名(英文名)」,传英文名);连接键复选下拉 X join X / Y join X / Not Key(默认),Not Key 与前两者互斥;非 feature/exclude 角色新列名锁定 {ROLE}_COL 大写不可编辑,feature/exclude 可自定义;冲突后缀在新列名列标注;确认后生成 column_mapping 写入 run 级 config 并落库,改标记录 source=user_modified
- 确认写入:run 级 config runs/{run_id}/config.json(起 run 时复制 default_config.json 创建,本 run 全部工具统一读取),不改 default_config.json;[CONFIRM] 回传由 webui server 结构化分流(校验+写 config+更新信封),不进主 Agent LLM;确认后 server 注记通知主 Agent 继续 WORKFLOW 下一步拼表前清洗(pre_join_clean)
- 信封阶段:results.phase=roles_pending(待确认)/ confirmed(已确认);前端按 phase 渲染角色卡或收起
- 产物:{run_id}_column_role_infer.json(列角色表:file_key/column/role/join_key/new_name/suspect/basis/source;results.key_matrix=文件×键可用性矩阵 {file_key: {规范键名: true/false}},由角色表确定性派生,元数据整理非计算,供确认卡辅助展示哪个文件有哪些连接键)

**拼表前清洗(pre_join_clean,tools/data_clean.py,预处理 Agent)**
- 列名映射:按 config data.column_mapping 逐文件执行改名(规范名 + 冲突后缀);后续规则匹配均基于改名后列名
- 决策点(单卡):逐列确认替换值——主表逐列=所属文件/列名(新列名+中文含义)/疑似特殊值候选+命中数/待替换值列表可编辑/替换目标默认 nan 可填数值;支持规则级搜索(前缀/包含子串)批量归入;参考区=清洗前置分析指标统计表+LLM 替换建议(复制建议=预填,点确认才生效);确认后 server 将 decisions.clean_values 整体替换写 config data.clean_rules 并写回分析信封 user_confirmed=true(确认契约见 AGENT/main_agent.md「决策点结构化确认契约」)
- 执行门控:工具执行前复核分析信封 {run_id}_analysis_pre_join_clean.json 的 user_confirmed=true,未确认不执行(决策门控非数据输入依赖,口径见 AGENT/analysis_agent.md「清洗前置分析」)
- 特殊值替换(special_replace):仅对【指标】列(角色=feature,读 column_role_infer 产物,以 new_name 匹配改名后列名)执行;按 config data.clean_rules 逐条 {file_key,col,values,fill},指标级精确列名匹配(col=映射后列名),该列 values 中值替换为 fill(fill=null 转 np.nan,数值=自定义替换值);values 空=该列不清洗;规则由清洗前置分析按 clean_presets 展开预填,用户确认后 server 整体替换写 run 级 config
- 日期格式化:「ds_cols」(默认 [],确认时由 role=ds 列的 new_name 写入)中的日期列统一转 %Y%m%d(如 2024-10-31 → 20241031)
- 月份派生:config「month_derive_from」非空(data_Y 无 month 列,确认时写入,值=ds)时,日期格式化后从该列在内存中派生 month 列(%Y%m 整型),派生先于 csv 写入完成(单次写入,见下条),随清洗结果一次性写入 runs/{run_id}/data/{run_id}_Y_Cleaned.csv,摘要记 month_derived:{from,n_rows};源列存在空值 → invalid_data;month_derive_from=null 时不派生,month_col 以 data_Y 自带列为来源(见本文件「数据规范」)
- 处理明细 details:逐文件落 results.files.<file_key>.details=[{action,col,rule,n_rows}],按处理发生顺序记录——rename 逐实际改名列(rule=旧名 → 新名,n_rows=文件行数);special_replace 逐规则逐命中列(rule=值列表 → fill(fill=null 显示 nan),n_rows=命中数,仅记 hit>0);ds_format 逐 ds 列(rule=日期 → %Y%m%d,n_rows=非空数);month_derive(rule=源列 → %Y%m 整型,n_rows=文件行数);既有 rules_hit/ds_converted/month_derived 汇总保留
- 成功产 artifact {run_id}_pre_join_clean.json:清洗摘要(逐文件 clean_rules 命中、ds 转换、month 派生)与处理明细 details 写入信封 results;单次写入——每个文件(X 各文件与 Y)的全部处理(列名映射/特殊值替换/ds 格式化/month 派生)在内存中完成后,最终仅执行一次 csv 写入,写入是该文件预处理的最后一步,禁止先写入→再派生→再重写,节约计算消耗;清洗结果写 runs/{run_id}/data/{run_id}_X_Cleaned<file_key>.csv(X 多文件时逐文件产出)与 runs/{run_id}/data/{run_id}_Y_Cleaned.csv,供宽表连接(data_join)读取;失败信封落 runs/{run_id}/errors/{run_id}_pre_join_clean.json

**宽表连接(data_join,tools/data_join.py,预处理 Agent)**
- 读取拼表前清洗(pre_join_clean)产出的清洗 csv 文件;先各 data_X 按 x_join_x_keys 顺序累积 inner join(基文件=可用 x 键最多的 X,并列按 config data.data_x 顺序取先;每步连接键=该文件可用 x 键 ∩ 累积宽表已有 x 键,交集为空 → invalid_data),再以 data_Y 为基表按 y_join_x_keys 连接,产出建模宽表 runs/{run_id}/data/{run_id}_joined.csv;复合键按列列表 merge,不拼接字符串、不做键值归一化
- 快速预检(--precheck,一律只预检,含单 X、全匹配情形):按正式连接同一顺序、同一每步键集逐步算匹配率,一律落同一信封 results.phase=precheck_pending,不落 csv、不做 Y 正式合并校验;报告由 build_precheck_report 产出(与拼表前预检 role_precheck 共享单源):results.files=[{file_key, rows, cols, keys(可用键子集), order(X 按连接序 1 起、Y 末位)}]、results.x_join_steps=含基表全量 X 连接步(每步含 keys 与累积宽表 wide_rows/wide_cols)、results.y_match={rows, matched, unmatched, match_rate, wide_rows, wide_cols}(Y left join 匹配率与最终宽表 shape,实际 merge 取 shape 不落地)、summary={files, steps};是否正式连接由用户裁决(决策点,不设硬阈值;用户回角色卡改标重跑,或对话明确继续 → 主 Agent 传 force=true 跳过预检正式连接);调度器完成判定特判:phase=joined 才算 data_join 完成,precheck_pending 信封不算(防流程误推进)
- 连接键:config x_join_x_keys/y_join_x_keys(确认时由 join_key 标记列的 new_name 写入);y_join_x_keys ≥1 必需;每个 x 键存在于至少一个 data_X 且每个 data_X 至少有 1 个可用 x 键,y 键存在于 Y(X 侧存在性由合并后宽表校验兜底);target/month/feature/exclude 角色列作键 → 报错信封含列名与角色;重复匹配:各 data_X 按其可用 x 键子集查重复,Y 与合并后宽表按 y 键查重复;键缺失、键交集为空或重复匹配 → status=「invalid_data」,提示用户回角色卡改标后重跑,禁止 Agent 推理候选
- 连接校验(内置,不设硬阈值、不写 config):正式连接逐文件展示行数、未匹配行数、匹配率与该步实际连接键(join_details 每步含 keys 字段,X 步含累积宽表 wide_rows/wide_cols);匹配率<100% → 展示行数差与缺失行数占比,提示「请检查关联键」,转交用户判断是否继续(决策点)
- 派生划分:按 config「split_col」整型切分点与 month_col 比较,month <= 切分点 → base_data,month > 切分点 → test_data,写入宽表 split 列
- 产物:{run_id}_data_join.json(results.phase=precheck_pending 预检待裁决 / joined 正式连接完成;行数、逐文件匹配明细、target 分布、清洗摘要,及数据体检摘要:base_data/test_data 样本量、各月样本量、坏率)
- 此后全部步骤只读宽表,不再触碰原始文件

**文件清单(list_files,tools/common/list_files.py,预处理 Agent,辅助步骤)**
- 输入:--input 目录实际路径(用户在对话中提供);路径不存在或非目录 → status=「error」(退出码 2),仅输出错误文字
- 行为:递归全部子目录,列出所有文件(含隐藏文件,不含目录本身),按(层级,相对路径)排序;层级列:当前目录/一级子目录/二级子目录……
- 输出:三列 Markdown 表(文件名/层级/绝对路径),经 stdout 单行 JSON 的 results.markdown 返回,Agent 渲染给用户
- 不落库:成功/失败均不产 artifact、不落 errors/;不入 WORKFLOW、不作任何步骤上游依赖;--config/--run-id 仅为协议兼容,本工具不使用
- 通用工具:位于 tools/common/;webui 入口由 server 通用工具分支直调执行(用户对话发送「{"list_files":{"input":"<目录路径>"}}」触发,清单原文直回对话列,口径见 AGENT/main_agent.md【通用工具调用】);终端入口当前仅授权预处理 Agent 调用,未来可授权其他 Agent