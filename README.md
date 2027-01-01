# OpsPilot · 智能运维故障诊断助手（Python）

> **当前进度**　Vue 3 工作台支持 SSE 诊断、调用计量、回放对比和 BM25 手册检索。普通入口支持版本化知识库、三路检索、原文摘录问答和有限追问。LangGraph 使用只读回放，LangChain 消息与用量协议已离线验证。普通启动不注入模型替身，缺少模型或检索器时诊断返回 503，状态接口仍然可用。LIVE 未开放。

**只想看效果**　仓库根目录运行 `uv run --directory backend python -m evals.demo --ui`，打开 [工作台](http://127.0.0.1:8091/)。已装 Docker Compose 也可以直接执行 `docker compose up --build`。两者任选一种。想导入自己的手册请看[普通知识库](#隔离数据库测试)，演示入口只读。

## 用 Docker Compose 打开离线演示

在根目录的 PowerShell 执行 `docker compose up --build`，就绪后访问 [工作台](http://127.0.0.1:8091/)，依次选择 R01、R02、R03 并点击「开始诊断」。首次构建需要下载基础镜像与 npm、Python 依赖。运行时只使用内置手册、模型替身和离线回放，不提供普通知识库。容器内部监听 8091，宿主仅发布到 127.0.0.1。按 Ctrl+C 停止，再运行 `docker compose down` 清理本项目。

若提示端口占用，保留原服务，执行以下命令后访问 [备用端口](http://127.0.0.1:18091/)。

```powershell
$env:OPSPILOT_DEMO_PORT='18091'
docker compose up --build
```

## 一条命令启动演示（本机 Python）

在仓库根目录执行

```powershell
uv run --directory backend python -m evals.demo --ui
```

打开 [本地工作台](http://127.0.0.1:8091/)。无需密钥或数据库。页面和 API 共用一个回环端口，按 Ctrl+C 关闭。端口已占用时追加 `--port 18091`，浏览器同步改用该端口。

首次准备 Python 3.12、uv、Node.js 和 npm（本机验证 Node.js 24）。首次安装依赖可能需要访问包仓库，若要提前准备，在根目录运行

```powershell
uv sync --directory backend --locked
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

后续只需上面的一条启动命令。启动器按文件时间和资源清单检查构建，页面缺失或过旧时调用 npm 构建。需要安装前端依赖时按锁文件执行 npm ci。构建失败会停止启动，请按上面的准备步骤修复。保留开发热更新时使用下方双终端方式。

在 frontend 执行 `$env:OPSPILOT_TEST_SAME_ORIGIN='1'; npm.cmd run test:e2e` 可复验同源演示。另开终端即可恢复 Vite 代理测试。

用户问「最近五分钟，为什么我的提交一直显示 QUEUED？」。OpsPilot 会先查阅判题手册，再按需读取队列、服务状态或脱敏日志，给出有出处的判断。证据不够时，报告应说明还缺什么。

| 观察到的现象 | 应给出的判断 |
|---|---|
| 消息积压、消费者为 0、Worker 已停止 | 当前消费中断，优先核实 Worker 停止原因 |
| 队列为空、消费者在线、投递器关闭、日志确认新任务已受理 | 优先排查任务投递环节 |
| 只有「排队很久」一句描述，运行数据无法获取 | 列出可能原因和待查项，保留不确定性 |

## Windows 与 PyCharm 十分钟演示

先按上面步骤安装依赖并构建页面，下载时间单列。Windows 实测使用 Python 3.12、Node 24 和 Edge。以下运行配置用相同工作目录和解释器在 PowerShell 复验，未操作 IDE 界面。

1. 前两分钟，在 PyCharm 打开仓库根目录，Python 模块填 `evals.demo`，参数填 `--ui`，工作目录选 `backend`，解释器选 `backend\.venv\Scripts\python.exe`。也可以在 backend 的 PowerShell 直接运行 `.\.venv\Scripts\python.exe -m evals.demo --ui`。
2. 第 2～5 分钟，打开终端显示的本机地址。确认「离线回放」，运行 R01 并展开 T1、T2，查看积压、消费者数和 Worker 状态。展开「阶段与请求用量」，缺少价格时费用未知。
3. 第 5～8 分钟，固定 R01 后改选 R02，用相同问题和五分钟窗口对比投递与消费。关闭对比再选 R03，观察超时后队列状态仍未知。
4. 第 8～10 分钟，切到「手册检索」，搜索 `judge_task` 查看投递环节。回到诊断，重置，最后用 PyCharm 停止按钮或终端 Ctrl+C 关服务。

## 只检查普通应用的状态

使用 Python 3.12 和 uv。在仓库根目录的 PowerShell 中执行

```powershell
uv sync --directory backend --locked
uv run --directory backend uvicorn app.main:app --host 127.0.0.1 --port 8091
```

如果工作目录已经是 `backend/`，使用下面的命令安装依赖、运行测试和启动服务

```powershell
uv sync --locked
uv run pytest -q
uv run uvicorn app.main:app --host 127.0.0.1 --port 8091
```

在另一个终端执行 `Invoke-RestMethod http://127.0.0.1:8091/api/status`。正常响应为 HTTP 200，`data.status` 为 `UP`，每次请求的 `requestId` 不同。这里只检查应用进程。若端口占用，启动和请求时都换成同一个空闲端口。按 Ctrl+C 停止服务。

PyCharm 使用 **Python 模块** 运行配置，模块名填 `uvicorn`，参数填 `app.main:app --host 127.0.0.1 --port 8091`，工作目录选仓库的 `backend`，解释器选 `backend\.venv\Scripts\python.exe`。直接从根目录启动时缺少 `--directory backend` 可能导致找不到 `app`。

## 本地演示服务

在仓库根目录的 PowerShell 执行 `uv run --directory backend python -m evals.demo`。默认只监听 127.0.0.1，端口占用时追加 `--port 18091` 并同步调整请求端口。在另一个终端执行

```powershell
$body = @{target='creepoj'; mode='REPLAY'; caseId='R01'; question='最近五分钟提交一直排队，帮我分析原因。'; windowMinutes=5} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8091/api/diagnoses -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body)) | ConvertTo-Json -Depth 8
```

只在演示入口注入模型替身、手册 BM25 和回放观测。回环 HTTP 实测 R01 查队列与 Worker，引用 D6、T1、T2，停止原因未知。R02 查队列、投递器与受理日志，引用 D1、T1～T3，单条任务去向未知。R03 只取得超时，无有效引用，队列状态未知。

## Vue 诊断工作台

Windows 上在仓库根打开两个 PowerShell 终端。需要 uv、Python 3.12 和 Node.js（已验证 24.11.1）。

1. 后端执行 `uv run --directory backend python -m evals.demo`。
2. 前端执行 `Set-Location frontend`，首次运行 `npm.cmd ci`，然后 `npm.cmd run dev`。打开 Vite 显示的 127.0.0.1 地址。若后端改用 18091 端口，在启动前端前执行 `$env:OPSPILOT_PORT='18091'`。

演示模式下选择 R01，按 Ctrl+Enter，展开右侧 T1 查看队列摘要与时间，展开 T2 查看 Worker，点击 D 编号查看手册原文与版本。案例与观测均为本地回放。前端验证在 frontend 执行 `npm.cmd test`、`npm.cmd run typecheck` 和 `npm.cmd run build`。

### 浏览器回归

先在根目录执行 `uv sync --directory backend --locked`。在 frontend 执行 `npm.cmd ci` 后用 `npm.cmd run test:e2e`，快速单测仍是 `npm.cmd test`。Windows 默认使用 Edge。未安装时在 frontend 执行 `npx.cmd playwright install chromium`，设置 `$env:PW_CHANNEL='chromium'` 后运行。测试在独立的回环端口自启并回收演示与 Vite，失败截图只保存在已忽略的 test-results 中。

Edge 演示回归覆盖 3 项回放和 7 项受控交互，知识库回归另行运行。真实核心流程 R01、R02、R03 各发送一次流式诊断 POST，查手册、固定与开关对比没有追加诊断请求。另测窄屏、键盘、不同窗口、取消、迟到数据、提前 EOF 和服务错误。

### 两分钟对比演示

1. 选择 R01，开始诊断。沿流式时间线展开 T1 和 T2，核对积压、零消费者和 Worker 状态，点击「固定本次结果」。
2. 改选 R02，保持相同问题和窗口，开始诊断后点「与当前结果对比」。按工具和参数核对空队列、投递开关和受理日志。左右两侧的证据编号只在各自请求内有效。
3. 关闭对比，运行 R03。队列 TIMEOUT 只说明状态未知。点击重置清除当前和固定结果。停止、切换或关闭页面会取消在途请求，不自动重试。

每次提交只发送一个流式 POST。对照仅使用本页内存中两次收到 final 的结果，打开对比不再请求后端。

## 工作清单

| 业务能力 | 完成条件 | 状态 |
|---|---|---|
| 应用骨架 | 无外部服务可启动，状态接口及测试通过 | 已通过 TestClient 与两种入口的本机 HTTP 验证 |
| 文档入库 | 文档重复导入不产生重复片段，失败保留旧版 | 已在专属 pgvector 临时库验证导入、复用、覆盖冲突、删除和回滚 |
| 检索与问答 | 能定位来源，比较语义、关键词与混合召回 | 正式库支持 BM25、VECTOR、HYBRID 及带版本引用的问答，真实语义质量待评测 |
| 工具与诊断 | 相同排队现象下区分原因，证据不足时停止 | 已接通 LangGraph、只读回放和报告核验，真实模型待接入 |
| 回放与效果验证 | 对照固定用例，留下可重跑的报告和失败样本 | R01～R08 离线自动检查 8/8 通过，语义复核及真实模型评测待做 |

## 隔离数据库测试

普通服务可在 backend 使用 `uv run python -m app.main --ui` 同源打开知识库。只读能力接口不公开内部配置。覆盖时请先翻到对应文档所在页，确认所见 ID 和修订。删除与覆盖遇到冲突都需要重新确认。固定手册演示不提供写入功能。

先在 frontend 运行 `npm.cmd ci` 和 `npm.cmd run build`。按下文设置 Docker 后，在 backend 执行 `uv run python -m tests.browser` 会在临时隔离库启动普通应用、回环协议替身和 Edge 测试。测试要求专属实例标识，不在日常运行的服务上验收删除。

普通知识库与固定手册演示分开启动。按 [配置表](docs/project-conventions.md) 在进程环境设置专属 PostgreSQL 和受控兼容服务，空占位见 backend/.env.example。模型开关启用后，导入文本及查询可能发送给配置的服务，只使用允许发送的材料。首次或从旧版升级时先停旧进程，在 backend 运行 `uv run python -m app.main --init` 显式建表，随后用 `uv run python -m app.main` 启动普通 API，前端仍可通过 Vite 代理。普通 ASGI 对象 app.main:app 默认不加载配置。LIVE 始终关闭。

| 普通入口配置 | 可用功能 |
|---|---|
| 无 | 状态接口 |
| 已初始化的专属库 | 文档列表、按版本删除、BM25 |
| 库与已启用的 Embedding | 增加导入、覆盖、向量与混合检索 |
| 库与已启用的聊天 | 问答和回放诊断，未配置向量时按 BM25 检索 |

以下测试由程序创建临时配置，使用本地 HTTP 替身，无需个人密钥。

进入 backend 后执行 `uv run pytest -q` 只跑离线测试。显式数据库验收需要本机 Docker 和镜像 `pgvector/pgvector:0.8.1-pg17`。Windows 使用现有 WSL Docker 时先在 PowerShell 中执行 `$env:OPSPILOT_TEST_WSL='Ubuntu'`，本机原生 Docker 不设此变量。执行 `uv run python -m tests.database` 收集 tests/db_*.py。每次创建随机专属库、凭据和回环端口，探测引擎、扩展及余弦排序，结束自动停止并回收容器。异常退出仅对启动时打印的容器 ID 运行 docker stop，WSL 下加前缀 `wsl.exe -d Ubuntu --`。无法连库或未收集到测试时失败退出。

### 检索与诊断复查

- 普通服务在共享版本未变化时复用一个有界 BM25 索引。旧库先停旧进程并执行上方初始化，详见[数据库升级](docs/database-design.md)。精排、向量重试均为关闭的本机注入实验。查询改写和补相邻块只在评测中运行。
- 普通问答只展示核验过的原文摘录。工作台追问仅带最近两条用户问题，重新检索。新提问、清空或离开页面后不再沿用旧问题。保守匹配可能拒绝同义表述，引用相关性仍需复查。
- 诊断后展开「请求用量」查看首事件、最慢阶段、缓存、用量缺口和请求 ID。持久化默认关闭。仅对专属库设置 `OPSPILOT_TRACE_ENABLED=true`，重启后在本机打开 `http://127.0.0.1:8091/api/traces/{requestId}`，替换花括号和 ID。详见[字段和保留期](docs/api.md)。
- 在 backend 运行 `uv run python -m evals.strategies` 与 `uv run python -m evals.expanded_set` 可复查[检索实验](docs/evaluation.md)。回放入口仍可在没有数据库或密钥时独立使用。

## 离线验证

完整复现命令与已知误答见[交接记录](docs/evaluation.md#p60-干净工作树复验)，考后从[四次练习](docs/development.md#考后四次练习)开始。

从仓库根目录在 Windows PowerShell 运行全部场景并生成报告

```powershell
Set-Location backend
uv sync --locked
uv run pytest -q
uv run python -m evals.replay --all --json build/replay.json
```

P08 历史验收共 107 项测试通过。8 例共调用模型替身 23 次、只读工具 15 次。R01、R02、R07 有证据支持判断，其余 5 例保留不确定性。报告写入已忽略的 `backend/build/`，自动检查未通过时退出码为 1。见[八组回放记录](docs/evaluation.md#八组离线回放)。

在 `backend/` 执行 `uv run python -m evals.replay --cases R01 R02 R03`。命令显式注入模型替身和回放工具，无需启动 HTTP 服务。R01 实测经过 `retrieve → decide → observe → decide → observe → decide → finalize`，调用模型替身 3 次、工具 2 次。R02 查询投递器和受理事件，R03 将队列超时保留为未知。

在 `backend/` 执行 `uv run pytest -q tests/test_chunking.py tests/test_ranking.py`。手册测试只读取 [queue-runbook.md](examples/queue-runbook.md)。默认切出 6 段，以片段序号作为本次测试的 ID，仅对正文分词。查询 `PENDING`、`消费者为零`、`沙箱连接错误`，首条命中依次为投递环节、消费环节、执行与恢复。口语问法「交了题一直在等」与正文没有共同分词，BM25 未命中。RRF 使用固定排名核对公式，尚未测量真实向量召回效果。

在 `backend/` 单独验证 P04～P06 的回放、执行器和报告核验

```powershell
uv run pytest -q tests/test_replay.py tests/test_executor.py tests/test_finalize.py
```

测试显式指定工具请求和候选主张。回放时钟固定为 `2027-01-20T08:00:00Z`，只有 5 分钟窗口有样例日志计数。R01 的队列积压、无消费者和 Worker 停止能支持消费中断。将消费者数改为 1，或在引用中加入不存在的 `T99`，同一主张会被拒绝。详见[证据核验规则](docs/retrieval-and-agent.md#离线回放和报告核验)。

## 文档索引

| 文档 | 解决的问题 |
|---|---|
| [AGENTS.md](AGENTS.md) | Codex 每次改代码应遵循哪些边界 |
| [architecture.md](docs/architecture.md) | 应用如何分层，哪些数据从哪里来 |
| [project-conventions.md](docs/project-conventions.md) | 工程结构、配置、权限与测试约定 |
| [api.md](docs/api.md) | HTTP 请求、返回值、事件和错误处理 |
| [database-design.md](docs/database-design.md) | PostgreSQL 表、向量维度与覆盖导入 |
| [retrieval-and-agent.md](docs/retrieval-and-agent.md) | BM25、RRF、重排、工具调用和停止条件 |
| [evaluation.md](docs/evaluation.md) | 如何搭建题集、做对照并解释失败 |
| [development.md](docs/development.md) | 48 小时预算、提交顺序与 Codex 启动任务 |
| [queue-runbook.md](examples/queue-runbook.md) | 可以直接导入的首篇排障手册 |
| [replay-cases.md](examples/replay-cases.md) | 给测试使用的模拟观测与预期结果，禁止导入知识库 |

## 技术路线

Python 3.12、FastAPI、LangGraph 和 LangChain Core。uv 管理依赖，pytest 验收。Vue 3、TypeScript 和 Vite 提供工作台，Vitest 与 Playwright 分别验证前端逻辑和浏览器交互。PostgreSQL 与 pgvector 已在专属临时库实测，真实供应商接入待验证。
