# OpsPilot 开发顺序与考后阅读路线

[返回入口](../README.md) · [整体架构](architecture.md) · [协作约定](../AGENTS.md)

## 考后四次练习

以下命令在 backend 执行。先按 [README](../README.md#隔离数据库测试) 准备环境。数据库练习只用 tests.database 创建的临时实例，可在单独的 PowerShell 终端设置 PYTEST_ADDOPTS，做完关闭该终端，避免后续测试被筛选。

### 1. 文档覆盖与事务

从 [store.py](../backend/app/knowledge/store.py) 的 `Knowledge.put` 进入，跟到 `prepare` 与 `validate_vectors`。在计算 missing 和进入写事务处打断点，比较相同输入、部分变化和并发覆盖。把 revision 条件更新与 Java 乐观锁对照，把 knowledge_generation 看成一次提交后可见的缓存版本。

```powershell
$env:PYTEST_ADDOPTS='-k concurrent_http_writes'
uv run python -m tests.database
```

可把筛选项改为 `db_documents` 观察 ENCODE 的复用次数，再回到并发测试核对一方成功、另一方冲突。面试时可以问，为什么在事务外调用向量服务，进入事务后却还要校验文档版本？

### 2. 检索和引用

从 [search.py](../backend/app/knowledge/search.py) 的 `search` 读起，再看 [answers.py](../backend/app/knowledge/answers.py) 的 `answer` 和 `check_claims`。在 matches_topic 分支打断点。一次检索像读事务中的快照，回答引用保留当时的片段，不能用新版本替换旧证据。

```powershell
$env:PYTEST_ADDOPTS='-k grounding'
uv run python -m tests.database
uv run python -m evals.grounding
```

先看 Worker 与 Scheduler 的对照，再定位 N05。面试时可以问，即使原句和证据 ID 都存在，为什么还可能答错单位或条件？

### 3. LangGraph 与工具预算

从 [workflow.py](../backend/app/diagnosis/workflow.py) 的 `decide` 跟到 `observe` 和 [executor.py](../backend/app/tools/executor.py) 的 `execute`。在 begin_model_call 前打断点，比较模型次数、工具尝试次数和剩余时间。像 Java 服务的请求超时预算，每一轮只能使用剩余时间。

```powershell
uv run python -m evals.replay --cases R01 R03 R08
```

检查 R03 的未知状态和 R08 的权限边界。面试时可以问，发生超时后，为什么不能用零消费者补齐报告？

### 4. SSE、取消和计量

从 [main.py](../backend/app/main.py) 的 `EventStream.__call__` 进入，在等待 FIRST_COMPLETED 后暂停。查看 [Trace.record](../backend/app/diagnosis/trace.py) 和 [Meter.summary](../backend/app/meter.py)。对比 Java 异步请求断开连接与取消后台任务，二者需要显式关联。

```powershell
uv run pytest -q tests/test_stream.py
```

观察挂起的模型任务如何结束，随后在演示页面展开用量。面试时可以问，累计调用次数为何不能跨步骤相加，未上报 Token 又为什么不能按零计费？

## 早期工程起点（历史计划）

以下任务保留原始时间预算，已实现部分无需重复搭建。当前验收以 [P60 记录](evaluation.md#p60-干净工作树复验) 为准。

解压后将 OpsPilot 目录作为独立仓库的根目录。根目录直接包含 README.md、AGENTS.md、docs、examples。用熟悉的编辑器打开根目录，先完成一次无数据库、无模型、无外部账户的请求。建议在本机或 WSL 里选定一个 Python 环境并贯穿后续开发。

## 第一条可直接复制给 Codex 的任务

```text
请在当前 OpsPilot 仓库完成第一个可运行的 Python 任务。先读根目录 AGENTS.md、
README.md 和 docs 下的 architecture.md、project-conventions.md、api.md、development.md。
先检查已有文件和 Git 状态。只在本仓库修改，保护用户已有工作。

1. 如果目前仅有文档，在 backend/ 使用 Python 3.12 和 uv 创建 pyproject.toml、
   uv.lock、app/main.py、tests/test_status.py 以及必要的包文件。
   只加入 FastAPI、Pydantic、Uvicorn 和测试所需的 pytest、HTTPX。
   若已有 Python 工程，复用现有入口与兼容配置，不再生成第二份。
2. 只实现 GET /api/status，按 docs/api.md 输出 code、message、requestId、
   data.service、data.status。requestId 由程序生成，非空且不同请求不复用。
   无密钥、无数据库时能启动。不创建知识库、图、前端或额外中间件。
3. 补齐 .gitignore 与 README，默认使用本机回环地址 127.0.0.1:8091。
   说明如何安装依赖、运行服务和执行测试。忽略虚拟环境、密钥与缓存，保留锁文件。
4. 使用 TestClient 编写成功响应契约与连续两次请求 ID 的测试。
   在 backend/ 运行 uv sync --locked 和 uv run pytest -q，再用
   uv run uvicorn app.main:app --host 127.0.0.1 --port 8091 实际启动，
   发起一次 HTTP GET，检查 JSON 和状态码，最后仅关闭本次启动的进程。
5. 报告真实执行结果和未验证项，按实际情况更新 README 进度。
   从一次请求出发，结合我已有的后端开发经验讲清路由、返回模型、测试如何关联。
   不自行 commit、push，不修改 creepOJ。
```

## 48 小时目标预算

在原有 36 小时之外增加 12 小时，平均分到 30 个有效学习日为每天多 24 分钟。新增时间用于基本功和异步 I/O。时间是学习预算，实际以每个任务的验收结果为准。

| 时间 | 任务 | 可检查的交付 |
|---|---|---|
| 6h | Python 与工程入口 | 完成首条任务。用类型标注和字典处理一条观测，独立写 pytest 参数化测试 |
| 6h | 异步与工具边界 | 使用固定的异步测试函数模拟正常、超时、取消。能解释 await、事件循环、阻塞及资源释放 |
| 3h | 首次模型调用 | 受控调用一个聊天模型。离线桩与真实请求分开，记录超时和可用用量 |
| 5h | 入库和向量 | 导入排队手册，验证重复导入、维数错误、失败回滚 |
| 4h | 语义检索与问答 | VECTOR 搜索返回标题与摘录。问答附引用，没依据时说明缺口 |
| 5h | 混合检索 | 独立实现 BM25、RRF，手算验证融合顺序，和单路检索对照 |
| 6h | 工具与图编排 | 用 LangGraph 连接四个节点，跑通 R01、R02、R03。超时、重复请求、非法引用可控 |
| 5h | 真实观测 | 三类工具有回放，隔离环境至少接通一个只读来源，其余明确标注 |
| 5h | 评测 | 逐例验证八个场景，补充检索问题，保留失败样本与对照结果 |
| 3h | 演示和复盘 | README 复现命令、一次故障演示、对照表和三分钟项目讲解 |

## 第二条任务：用异步函数验证工具超时

```text
继续 OpsPilot，只完成 Python 异步只读观测练习。不要接入真实系统、外部模型或向量库。
先读 docs/retrieval-and-agent.md、examples/replay-cases.md 和现有源码。
写一个小的队列状态查询函数，接收可替换的异步数据源和超时设置。
用 Pydantic 定义成功与失败观测，成功要保留真实的零值，超时或不可用时计数为 None。
根据 R01、R03 编写离线测试，补一个真实零积压和一个请求取消用例。使用标准库 asyncio
管理超时，取消信号继续向上传递。在 backend/ 执行 uv run pytest -q。
不创建新 HTTP 入口。最后说明如何区分超时、服务返回零、父任务取消这三种结果。
```

## 第三条任务：最小模型调用

```text
只增加 OpsPilot 的一次模型调用。读取现有工程和 docs/project-conventions.md。
选一个适配实际可用供应商的 LangChain 聊天模型接口。模型和凭据从本地配置读取，
外部调用默认关闭。没有配置时只验证离线替身，不发起计费请求。
有明确授权时用不含日志或用户数据的合成问题验证一次调用。
保留无凭据时状态接口可用的行为。测试正常、未启用、超时和上游失败，
输出可用的 Token 用量，不写原始对话和密钥。执行测试、更新文档并列出未验证项。
暂不创建聊天页面、向量库或图编排。
```

## 时间检查点

- **累计 12 小时**。关掉代码补全，自己为观测加一个字段，更新校验和测试，用自己的话说明异步 I/O 的作用。
- **累计 29 小时**。展示一次纯向量漏检、关键词命中或相反的案例。若融合没有提高指标，保留实际结果。
- **累计 35 小时**。同一句问题分别回放 R01、R02、R03，核对证据是否改变了诊断。此时已有最小演示，可先准备面试。
- **累计 48 小时**。只在简历中使用实际验证过的内容。没有真实数据源时明确标出回放。剩余时间不够就推迟前端、SSE、精排与更多数据源，保留测试和可复现说明。
