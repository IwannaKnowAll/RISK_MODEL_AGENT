# 风控建模 AGENT 测试报告(参数与崩溃场景)

- 日期:2026-12-12;范围:场景1-7(Melody 批准);方式:沙箱 TestClient 加载当前盘上码,真实 LLM,合成数据
- 本轮为修复后复跑(feature/param-type-guard:类型表单源+登记拒绝+缺参类型门+异常信封)
- 代码基线:main2-min_finish HEAD(git 干净);未改任何业务码;未触碰运行中的旧 server(127.0.0.1:8003)
- 结果:11 项,PASS 11,FAIL 0

| 场景 | 名称 | 判定 | 原因 |
|---|---|---|---|
| 1a | 多文件list登记 | PASS | list 未被登记且无异常 |
| 1b | 旧会话残留list+「继续」(真实处境) | PASS | need_params引导正常 |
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

### 1a 多文件list登记 — PASS

- 用户话术:`{"data_peek": {"input": ["/tmp/agent_probe_y6qywb_5/data/synth_X1.csv", "/tmp/agent_probe_y6qywb_5/data/synth_X2.csv", "/tmp/agent_probe_y6qywb_5/data/synth_Y.csv"]}}`
- 期望:类型非法被明确拒绝(不登记)
- 判定原因:list 未被登记且无异常
- 证据:error事件=None; step_params含data_peek=False; 失败信封存在=False; 助手文本前200字='入参类型非法,未登记:\n- 数据窥探(data_peek) input:应为字符串(一次一文件),实际为 list\n多文件请逐个登记,如 {"data_peek": {"input": "<文件路径>"}};登记后回复「继续」执行。'

### 1b 旧会话残留list+「继续」(真实处境) — PASS

- 用户话术:`继续`
- 期望:类型门视同缺键,need_params引导补参,不得裸抛异常
- 判定原因:need_params引导正常
- 证据:error事件=None; 失败信封存在=False; state={"state": "need_params", "step": "data_peek", "agent": "preprocess_agent", "decision": false, "missing_params": ["input"], "executed": [], "param_template": {"data_peek": {"input": "<待窥探文件路径>"}}}

### 2 input给目录→继续 — PASS

- 用户话术:`{"data_peek": {"input": "/tmp/agent_probe_44b6p235/data"}} → 继续`
- 期望:回显文件清单Markdown,零信封,不推进WORKFLOW
- 判定原因:清单正常回显
- 证据:error=None; pending={'input': '/tmp/agent_probe_44b6p235/data'}; 文本前200字='已理解为文件清单(list_files)请求,目录:`/tmp/agent_probe_44b6p235/data`。回复「继续」执行。'; 继续轮文本前300字='| 文件名 | 层级 | 绝对路径 |\n|---|---|---|\n| synth_X1.csv | 当前目录 | /tmp/agent_probe_44b6p235/data/synth_X1.csv |\n| synth_X2.csv | 当前目录 | /tmp/agent_probe_44b6p235/data/synth_X2.csv |\n| synth_Y.csv | 当前目录 |'

### 3 自然语言给路径→继续 — PASS

- 用户话术:`帮我看一下 data/synth_X1.csv 这个文件 → 继续`
- 期望:数据窥探(data_peek)真实执行,success信封落库
- 判定原因:执行成功信封落库
- 证据:error=None; step_params.data_peek={'input': 'data/synth_X1.csv'}; 文本前200字='回答\n\n已登记入参（自然语言解析入参）：\n\n`{"data_peek": {"input": "data/synth_X1.csv"}}`\n\n下一步待放行的步骤为「数据窥探(data_peek)」，执行 Agent 为预处理 Agent。回复「继续」即执行该步，执行一步后即停。\n\n如需同时窥探其他文件，请逐个登记：一次只接收一个文件路径，多文件将经重入逐个执行。'; 信封=/tmp/agent_probe_yy2hjuun/artifacts/20261212_165015/20261212_165015_data_peek.json, summary={'files': 1, 'file_key': 'synth_X1', 'n_rows': 1000, 'columns': 7, 'file_size': '47.40 KB', 'mem_estimate': '116.21 KB'}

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

- 用户话术:`{"list_files": {"input": "/tmp/agent_probe_d208gy__/data"}}`
- 期望:清单Markdown直回,零信封
- 判定原因:清单正常
- 证据:

### 7b 自然语言list_files→继续 — PASS

- 用户话术:`列一下 data 目录里有哪些文件 → 继续`
- 期望:放行直调清单,消耗pending,不推进WORKFLOW
- 判定原因:清单正常
- 证据:error=None; pending={'input': 'data'}; 文本前200字='已理解为文件清单(list_files)请求,目录:`data`。回复「继续」执行。'
