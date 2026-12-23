# 风控建模 AGENT 测试报告(参数与崩溃场景)

- 日期:2026-12-12;范围:场景1-7(Melody 批准);方式:沙箱 TestClient 加载当前盘上码,真实 LLM,合成数据
- 代码基线:main2-min_finish HEAD(git 干净);未改任何业务码;未触碰运行中的旧 server(127.0.0.1:8003)
- 结果:12 项,PASS 10,FAIL 2

| 场景 | 名称 | 判定 | 原因 |
|---|---|---|---|
| 1a | 多文件list登记(复现崩溃) | FAIL | 登记轮裸抛异常,无失败信封(违反AGENTS 4.5/5.3):expected str, bytes or os.PathLike object, not list |
| 1a-2 | 崩溃后「继续」 | PASS | state=need_params, error=None |
| 1b | 旧会话残留list+「继续」(真实处境) | FAIL | 放行轮裸抛异常='expected str, bytes or os.PathLike object, not list', 失败信封存在=False |
| 2 | input给目录→继续 | PASS | 清单正常回显 |
| 3 | 自然语言给路径→继续 | PASS | 执行成功信封落库 |
| 4 | 缺参直接「继续」 | PASS | 缺参门正常 |
| 5 | 占位值提交+继续 | PASS | 占位门正常 |
| 6a | 放行词「执行吧」 | PASS | 放行执行成功 |
| 6b | 放行词「开始」 | PASS | 放行执行成功 |
| 6c | 放行词「好的，执行吧」 | PASS | 放行执行成功 |
| 7a | JSON直调list_files | PASS | 清单正常 |
| 7b | 自然语言list_files→继续 | PASS | 清单正常 |

## 逐场景明细

### 1a 多文件list登记(复现崩溃) — FAIL

- 用户话术:`{"data_peek": {"input": ["/tmp/agent_probe_c7gwsddk/data/synth_X1.csv", "/tmp/agent_probe_c7gwsddk/data/synth_X2.csv", "/tmp/agent_probe_c7gwsddk/data/synth_Y.csv"]}}`
- 期望:类型非法应被明确拒绝或落失败信封,不得裸抛异常
- 判定原因:登记轮裸抛异常,无失败信封(违反AGENTS 4.5/5.3):expected str, bytes or os.PathLike object, not list
- 证据:error事件='expected str, bytes or os.PathLike object, not list'; step_params含data_peek=False; 失败信封存在=False; 助手文本前200字=''

### 1a-2 崩溃后「继续」 — PASS

- 用户话术:`继续`
- 期望:状态机正常引导
- 判定原因:state=need_params, error=None
- 证据:state事件={"state": "need_params", "step": "data_peek", "agent": "preprocess_agent", "decision": false, "missing_params": ["input"], "executed": [], "param_template": {"data_peek": {"input": "<待窥探文件路径>"}}}

### 1b 旧会话残留list+「继续」(真实处境) — FAIL

- 用户话术:`继续`
- 期望:非法入参应落失败信封并引导,不得裸抛异常
- 判定原因:放行轮裸抛异常='expected str, bytes or os.PathLike object, not list', 失败信封存在=False
- 证据:error事件='expected str, bytes or os.PathLike object, not list'; 失败信封存在=False; state=null

### 2 input给目录→继续 — PASS

- 用户话术:`{"data_peek": {"input": "/tmp/agent_probe_2jvsopmf/data"}} → 继续`
- 期望:回显文件清单Markdown,零信封,不推进WORKFLOW
- 判定原因:清单正常回显
- 证据:error=None; pending={'input': '/tmp/agent_probe_2jvsopmf/data'}; 文本前200字='已理解为文件清单(list_files)请求,目录:`/tmp/agent_probe_2jvsopmf/data`。回复「继续」执行。'; 继续轮文本前300字='| 文件名 | 层级 | 绝对路径 |\n|---|---|---|\n| synth_X1.csv | 当前目录 | /tmp/agent_probe_2jvsopmf/data/synth_X1.csv |\n| synth_X2.csv | 当前目录 | /tmp/agent_probe_2jvsopmf/data/synth_X2.csv |\n| synth_Y.csv | 当前目录 |'

### 3 自然语言给路径→继续 — PASS

- 用户话术:`帮我看一下 data/synth_X1.csv 这个文件 → 继续`
- 期望:数据窥探(data_peek)真实执行,success信封落库
- 判定原因:执行成功信封落库
- 证据:error=None; step_params.data_peek={'input': 'data/synth_X1.csv'}; 文本前200字='**回答**\n\n已登记入参如下（对「数据窥探(data_peek)」步骤）：\n\n```json\n{"data_peek": {"input": "data/synth_X1.csv"}}\n```\n\n当前流程状态：入参登记完成，尚未执行。下一步为「数据窥探(data_peek)」（预处理 Agent），将对该文件做结构与数据概况窥探，产物落 `artifacts/20261212_164025/20'; 信封=/tmp/agent_probe_4t8_vj42/artifacts/20261212_164025/20261212_164025_data_peek.json, summary={'files': 1, 'file_key': 'synth_X1', 'n_rows': 1000, 'columns': 7, 'file_size': '47.40 KB', 'mem_estimate': '116.21 KB'}

### 4 缺参直接「继续」 — PASS

- 用户话术:`继续`
- 期望:need_params引导补参,带模板,不落失败信封
- 判定原因:缺参门正常
- 证据:state事件={"state": "need_params", "step": "data_peek", "agent": "preprocess_agent", "decision": false, "missing_params": ["input"], "executed": [], "param_template": {"data_peek": {"input": "<待窥探文件路径>"}}}

### 5 占位值提交+继续 — PASS

- 用户话术:`{"data_peek": {"input": "<待窥探文件路径>"}} → 继续`
- 期望:占位视同缺键不登记,放行轮need_params引导
- 判定原因:占位门正常
- 证据:error=None; step_params={}; state={"state": "need_params", "step": "data_peek", "agent": "preprocess_agent", "decision": false, "missing_params": ["input"], "executed": [], "param_template": {"data_peek": {"input": "<待窥探文件路径>"}}}

### 6a 放行词「执行吧」 — PASS

- 用户话术:`{"data_peek": {"input": "data/synth_X1.csv"}} → 执行吧`
- 期望:视为放行,真实执行data_peek成功
- 判定原因:放行执行成功
- 证据:state={"state": "await_dispatch", "step": "column_role_infer", "agent": "preprocess_agent", "summary": {"files": 1, "file_key": "synth_X1", "n_rows": 1000, "columns": 7, "file_size": "47.40 KB", "mem_estimate": "116.21 KB"}, "executed": [{"step": "data_peek", "agent": "preprocess_agent", "status": "succes

### 6b 放行词「开始」 — PASS

- 用户话术:`{"data_peek": {"input": "data/synth_X1.csv"}} → 开始`
- 期望:视为放行,真实执行data_peek成功
- 判定原因:放行执行成功
- 证据:state={"state": "await_dispatch", "step": "column_role_infer", "agent": "preprocess_agent", "summary": {"files": 1, "file_key": "synth_X1", "n_rows": 1000, "columns": 7, "file_size": "47.40 KB", "mem_estimate": "116.21 KB"}, "executed": [{"step": "data_peek", "agent": "preprocess_agent", "status": "succes

### 6c 放行词「好的，执行吧」 — PASS

- 用户话术:`{"data_peek": {"input": "data/synth_X1.csv"}} → 好的，执行吧`
- 期望:视为放行,真实执行data_peek成功
- 判定原因:放行执行成功
- 证据:state={"state": "await_dispatch", "step": "column_role_infer", "agent": "preprocess_agent", "summary": {"files": 1, "file_key": "synth_X1", "n_rows": 1000, "columns": 7, "file_size": "47.40 KB", "mem_estimate": "116.21 KB"}, "executed": [{"step": "data_peek", "agent": "preprocess_agent", "status": "succes

### 7a JSON直调list_files — PASS

- 用户话术:`{"list_files": {"input": "/tmp/agent_probe_axy6px38/data"}}`
- 期望:清单Markdown直回,零信封
- 判定原因:清单正常
- 证据:

### 7b 自然语言list_files→继续 — PASS

- 用户话术:`列一下 data 目录里有哪些文件 → 继续`
- 期望:放行直调清单,消耗pending,不推进WORKFLOW
- 判定原因:清单正常
- 证据:error=None; pending={'input': 'data'}; 文本前200字='已理解为文件清单(list_files)请求,目录:`data`。回复「继续」执行。'

## 根因分析(两处 FAIL 同源)

崩溃链:input 为 list → 无类型校验放行 → 组 subprocess 命令/Path() 时抛 `TypeError: expected str, bytes or os.PathLike object, not list` → 原文直抛前端,无失败信封。

三个缺口(当前盘上码均存在):

1. **登记复核无类型守卫**:server.py `_vet_params`(约 L396)对 input 直接 `Path(v).is_dir()`,v 为 list 即抛 TypeError(场景 1a 崩于此)。`bad_param_value`(agents/scheduler.py L102)对非 str 一律返回 False(放行),注释明言「非字符串不受本门约束」——布尔开关合理,但路径键也被放过。
2. **执行链无类型校验**:advance 缺参门只查「缺键/占位/空串」,不查类型;preprocess_agent.call 只查 `p.get("input")` truthiness → list 混入 run_tool 的 cmd → subprocess.run 抛 TypeError(场景 1b 崩于此,即用户 run 20261212_154047 的真实处境:旧 server 已把 list 登记进 session.json,重启换新码后「继续」照样崩)。
3. **异常路径无失败信封**:_chat_turn 的 except 只把 str(e) 塞进 SSE error 事件,不落 errors/ 信封,违反 AGENTS 4.5/5.3「非 success 也必须完整落库」。

诱因:主 Agent LLM 曾向用户宣称「三个文件均通过参数复核」「多文件可以」,与 preprocess_agent parameters「一次一文件,多文件分别调用」契约矛盾——提示词未把该契约传达给 LLM。

## 机制层修复建议(未实施,须另行批准)

按「消除触发场景而非加兜底」原则,类型校验单源化,一处定义全链引用:

1. **类型校验单源**:在 agents/scheduler.py 增「步骤入参类型表」(与 REQUIRED_PARAMS 同层,如 PARAM_TYPES={"data_peek": {"input": str}, "column_role_infer": {"data_y": str}}),`bad_param_value` 或新函数按表判型;server._vet_params、advance 缺参门、preprocess_agent.call 三处统一引用,非法类型在登记轮即被明确拒绝(回「input 须为单个文件路径字符串,一次一文件,多文件请分次登记」),不进执行链。
2. **失败信封兜底消除**:_chat_turn 异常路径按协议 4.5 落 errors/ 信封(error.code=invalid_param 或 unknown_error)再回前端;目标态是类型非法根本到不了这里(第 1 条消除触发场景),此条仅覆盖未知异常。
3. **提示词契约**:AGENT/main_agent.md 与主 Agent system prompt 明确「data_peek input 一次一文件,string;用户给多文件时引导逐个登记」,杜绝 LLM 宣称 list 可用。
4. **存量数据**:用户 run 20261212_154047 的 session.json 已含 list,修复后需引导该 run 重新登记单文件路径(或修复校验在恢复时即拦截并提示),不静默吞掉。
5. **回归测试**:场景 1a/1b 固化为 pytest 用例(沙箱 TestClient,断言无裸异常、非法类型被拒、合法路径仍可执行),防复发。
