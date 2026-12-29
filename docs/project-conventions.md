# 工程与协作规范

[返回入口](../README.md) · [HTTP 契约](api.md) · [开发流程](development.md)

## 仓库与职责

根目录保存文档和 Git 元数据。后端默认 Python 3.12，UTF-8，四空格缩进。初期一个 FastAPI 服务，业务包按实际任务创建。

| 建议位置 | 责任 |
|---|---|
| `backend/pyproject.toml`、`backend/uv.lock` | Python 版本范围、依赖与可复现安装 |
| `backend/app/main.py` | FastAPI 应用入口、资源创建与释放 |
| `backend/app/api/` | 路由、Pydantic 请求与响应模型、异常映射 |
| `backend/app/knowledge/` | 文档解析、分块、入库和读取 |
| `backend/app/retrieval/` | 向量召回、BM25、融合与可选精排 |
| `backend/app/diagnosis/` | 图状态、诊断节点、报告核验与预算 |
| `backend/app/tools/` | 只读工具及回放适配 |
| `backend/sql/init.sql` | 首次引入 PostgreSQL 时创建，后续结构变更补增量脚本 |
| `backend/tests/`、`backend/tests/fixtures/` | 单元测试、接口测试及脱敏数据 |
| `backend/evals/` | 离线题集、命令行入口与指标统计 |
| `frontend/` | 核心接口稳定后按需创建的 Vue 3 页面 |

路由处理协议和校验，服务函数组织业务，数据访问层只访问本项目的库。检索算法使用带类型标注的小函数。外部依赖通过参数或 FastAPI 依赖注入替换。禁止让模型生成并执行任意 SQL。

## 依赖与配置

- 使用 [uv](https://docs.astral.sh/uv/guides/projects/) 创建项目、管理虚拟环境与锁文件。依赖按任务加入。首轮仅需 FastAPI、Pydantic、Uvicorn 和测试所用的 pytest、HTTPX。测试建议从 [FastAPI TestClient](https://fastapi.tiangolo.com/tutorial/testing/) 开始。
- 数据库阶段再引入 SQLAlchemy、psycopg 与 pgvector。遵循 [异步会话约定](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)。模型阶段选用一个与供应商匹配的 LangChain 适配包，不同时接多家。图编排阶段再引入 LangGraph。
- 在 `backend/` 工作。默认只监听 `127.0.0.1:8091`。提交无敏感值的 `.env.example` 与 `uv.lock`。忽略 `.env`、`.venv/`、缓存、构建输出与真实观测文件。若约定自动读取本地环境文件，必须显式实现加载逻辑并说明优先级。
- Pydantic 在 Python 内部采用 snake_case，对外字段与 [接口文档](api.md) 的 camelCase 一致。统一参数校验错误为 HTTP 400 和规定错误体，避免直接暴露默认详细异常。FastAPI 响应测试覆盖别名与错误体。
- 无需配置的功能独立可用。缺少模型或数据库配置时返回明确的功能不可用提示。不要在默认配置中连接个人或生产资源。

| 建议环境变量 | 何时需要 | 用途 |
|---|---|---|
| `SERVER_PORT` | 可选 | 修改本地端口 |
| `OPSPILOT_DB_URL`、`OPSPILOT_DB_USER`、`OPSPILOT_DB_PASSWORD` | 文档入库 | 独立 PostgreSQL 数据源 |
| `OPSPILOT_CHAT_MODEL`、`OPSPILOT_CHAT_KEY` | 问答与诊断 | 对话模型与凭据 |
| `OPSPILOT_EMBED_MODEL`、`OPSPILOT_EMBED_KEY`、`OPSPILOT_EMBED_DIM` | 向量化 | 模型标识、凭据、实际维数 |
| `OPSPILOT_EXTERNAL_AI_ENABLED` | 默认 false | 允许向已配置的外部服务发送获准的材料 |
| `OPSPILOT_LIVE_ENABLED` | 默认 false | 与模型开关独立，启用明确配置的只读观测 |

目前仅 `configured_model` 在显式注入聊天客户端时读取进程环境 `OPSPILOT_EXTERNAL_AI_ENABLED`，仅 true 放行。示例在 backend/.env.example，不自动加载文件。普通入口未配置供应商，开关单独打开仍然不可用，不读取模型名、密钥或 LIVE 配置。其余为预留键名。端点、服务范围和凭据只允许从受控配置读取。不要接受请求体中的任意主机路径、模型地址或文件系统路径。

诊断专用 DiagnosisChat 在图的剩余时限内只绑定白名单工具并 await 一次 ainvoke，无自动循环。接入供应商时必须关闭 SDK 重试并验证协议、用量、超时与出域范围。普通问答不绑定诊断工具，当前尚未开放。离线契约测试直接注入本地消息替身。

## 权限与失败处理

1. 初期限定本机单用户，不提供公网访问。前端使用同源代理，默认禁用跨域。真实观测另需本地访问令牌、允许的目标和短超时，凭据不发给模型。
2. 命令、URL、文件路径等不能由模型直接指定。文档和日志中的指令只作数据处理。工具只读且最小授权，只允许固定的队列、服务及日志事件类型。
3. 在工具侧用字段白名单构建摘要。输出前再次去除令牌、用户名、邮箱、连接串和业务内容。回放与真实观测不得混用。
4. 每个请求生成 `requestId`。记录模式、耗时、检索片段 ID、工具类型、状态和可用的用量统计。避免记录问题原文、原始工具结果、密钥和完整对话。用量未知时为 null。
5. 客户端可见错误只包含稳定业务码、简短提示和请求标识。调用远端模型、读日志和等待用户时不持有数据库事务。

## 提交前检查

- 纯逻辑检查切分、BM25、融合排序和预算边界。FastAPI 接口测试检查参数与错误体。数据库用独立测试库验证向量检索及导入回滚。
- 模型桩和工具回放可离线重跑。真实联调单列环境和结果，缺少配置时如实报告。禁止在测试中默认向外发送内容或计费。
- 更新实际启动方式、变更的契约、必要的 SQL 说明和验收结果。不得将估算耗时、演示数据或计划的优化写成已验证成绩。
