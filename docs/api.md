# HTTP 接口契约

[返回入口](../README.md) · [数据模型](database-design.md) · [工具执行边界](retrieval-and-agent.md)

> **已实现** `GET /api/status`、回放 `POST /api/diagnoses` 与 `POST /api/diagnoses/stream`。普通应用提供能力查询、文档导入、列表、删除、检索、问答和可选轨迹。演示实例另提供 `GET /api/demo` 与手册检索，不注册文档写入口。示例中的 ID、时间、分数和观测为模拟值。

## 通用约定

本机 `http://127.0.0.1:8091`。路径含 `/api`。JSON 使用 UTF-8 与 camelCase，数据库主键传十进制字符串，时间传 UTC ISO 8601。普通响应为 `{code, message, requestId, data}`，HTTP 成功时 code 为 `OK`，失败时 data 为 null。请求 ID 由服务端生成，敏感响应禁止 HTTP 缓存。

| 方法与路径 | 输入 | 成功时 data |
|---|---|---|
| GET /api/status | 无 | 服务名称、运行状态 |
| POST /api/documents | multipart 表单 | 文档、修订号、片段数及导入动作 |
| GET /api/documents | page、pageSize | total、page、pageSize、records |
| DELETE /api/documents/{id} | 必填查询参数 revision | deleted、id |
| POST /api/retrieval/search | 检索调试 | 实际策略、片段、耗时和告警 |
| POST /api/answers | 基于手册回答 | status、answer、citations |
| POST /api/diagnoses | 故障描述与观测模式 | 诊断结论、证据、行动建议与用量 |
| POST /api/diagnoses/stream | 同上，可选 | text/event-stream |

### 状态与导入

普通应用的 `GET /api/capabilities` 返回 mode=KNOWLEDGE 及 readable、embedding、chat、replay 四个配置能力布尔值，以及和演示共用的公开 cases（caseId、question）与 logWindows，不探测外部依赖。导入需要前两项同时启用。固定演示使用独立 `GET /api/demo`。未识别实例不允许发起写操作。

`GET /api/status` 仅检查应用进程能响应，HTTP 200。不能据此判断模型、数据库或 Worker 可用。

```json
{"code":"OK","message":"ok","requestId":"req-001","data":{"service":"opspilot","status":"UP"}}
```

导入字段为 `sourceKey`、`title`、`file`。逻辑名匹配 `^[a-z0-9][a-z0-9._-]{0,127}$`，标题去空白后 1～200 字符。单个非空 UTF-8 的 .md 或 .txt 文件，最大 1 MiB，拒绝二进制内容。只消费文件流，不拼接本地路径。新增、替换、无变化一律 HTTP 200。

```bash
curl -F 'sourceKey=creepoj-queue' -F 'title=判题排队排障手册' \
  -F 'file=@examples/queue-runbook.md' http://127.0.0.1:8091/api/documents
```

从仓库根执行上例。下方为 data 示例。

```json
{"id":"12","sourceKey":"creepoj-queue","revision":1,"chunkCount":5,"action":"CREATED"}
```

覆盖必须带用户确认的 documentId 与 expectedRevision。仅传其中一个返回 400，版本过期、同名重建或缺少覆盖前提返回 409 REVISION_CONFLICT。旧客户端仍能新增和完全相同的重传。冲突后保留文件并重新确认版本，不自动重试。

action 可为 CREATED、REPLACED、UNCHANGED。分页从 1 起，默认每页 20，最多 100。按 updatedAt、id 降序。每行有 id、sourceKey、title、revision、chunkCount、updatedAt。删除按 ID 和 revision 条件匹配，成功返回 `{"deleted":true,"id":"12"}`。未知 ID 为 404，过期修订号为 409。

### 检索与回答

演示应用独有 `POST /api/demo/retrieval`，参数 `{"query":"judge_task","topK":5}`。query 为 1～500 字符，topK 为 1～10。固定手册 BM25 返回去重 terms 和 results，每项包含本次检索的引用、score 与 parts。norm 为 k1 × (1 − b + b × 文长 / 平均文长)。分数只供单次查询内排序。这里的 D 编号不属于任何诊断请求。

`POST /api/retrieval/search` 的示例请求如下。

```json
{"query":"judge_task 长时间 PENDING 先查哪里？","strategy":"HYBRID","topK":5,"rerank":false}
```

query 去空白后 1～1000 字符。strategy 支持 VECTOR、BM25、HYBRID，默认 HYBRID。topK 默认 5，范围 1～10。rerank 默认 false，未注入精排器时 true 返回 400。仅本机实验显式注入时，在 topK 前提交原查询及最多 20 条候选正文（各 600 字符），两秒超时。按有限分数降序，同分保留原名次。超时、依赖错误或索引集合不完整时返回原顺序，warnings 含 RERANK_UNAVAILABLE，rerankApplied 为 false，分数为 null。无结果返回空数组。向量路径不可用时显式失败，不自动换成关键词策略。模型或维度不匹配返回 409 MODEL_MISMATCH，仍可显式指定 BM25。

```json
{
  "strategy":"HYBRID","rerankApplied":false,"elapsedMs":42,"warnings":[],
  "hits":[{"id":"D1","documentId":"12","revision":1,"chunkId":"43","sourceKey":"creepoj-queue",
    "sectionPath":"排队排障 / 投递环节","excerpt":"先确认最近是否存在已受理的任务。",
    "vectorRank":2,"keywordRank":1,"rrfScore":0.032522,"rerankScore":null}]
}
```

排名从 1 起。缺失或未启用的排名、分数用 null。结果数组顺序即最终顺序。诊断和问答中的文档引用复用 id、documentId、revision、chunkId、sourceKey、sectionPath、excerpt。

`POST /api/answers` 接收 `{"question":"PENDING 表示什么？"}`。question 去空白后 1～1000 字符。下方为 data 示例。

```json
{"status":"SUPPORTED","answer":"PENDING 只说明任务没有被成功领取。","citations":[{"id":"D1","documentId":"12","revision":1,"chunkId":"43","sourceKey":"creepoj-queue","sectionPath":"排队排障 / 投递环节","excerpt":"PENDING 只说明任务没有被成功领取。"}]}
```

模型 answer 每行必须是本轮可见的完整原句，按行对应 citations 中的一个编号，服务端逐句核验后才返回摘录，引用按首次出现去重。缺少词项关联、明确属性或缩写不符、检测到同句数值或否定冲突时保守拒答。当前规则可能误拒同义表达。词项重合不能证明语义相关，复杂冲突仍需人工复核。

可选 history 为最多两条非空用户问题，和当前问题用空格相连合计最多 1000 字符。只用于本轮检索，不重发旧答案、工具或引用。聊天只看到当前问题与新快照。工作台「追问」显式携带历史，「提问」开始新话题，切换页面或清空后丢弃内存上下文。对象不明确时请在当前问题补充条件。

若没有可支持回答的文档，返回 `INSUFFICIENT` 和空引用，说明缺口。纯问答不查询运行状态。

普通问答与诊断的检索在配置 Embedding 后使用 HYBRID，仅配置数据库时使用 BM25。有材料但无聊天能力返回 503。引用仅从去重后的本次材料中解析，虚构编号返回 502 INVALID_EVIDENCE，非法模型协议返回 502 PROTOCOL_ERROR。

### 故障诊断

演示 `GET /api/demo` 返回数据集级 `data.logWindows: [5]`。1～15 分钟窗口只约束日志。R02 在 5 分钟可见 12 条受理记录，改为 1 分钟日志为 UNAVAILABLE，保留空队列、1 个消费者和投递开关关闭的快照，无法确认这段时间的受理与投递故障。

SSE observation 和最终 observations 共用可选字段 `timeBasis`。SOURCE 表示来源采样，LOCAL_READ 仅指本机读取，不代表 Broker 采样时刻。缺失 observedAt 显示未知，旧版无来源时只展示观测时间。

演示入口（本机或 Compose）注册 `GET /api/demo`。标准成功体的 data 包含 `mode=REPLAY`、`model=OFFLINE_STUB` 和 cases（仅 caseId、question）。模型替身仅支持排队、沙箱及日志相关问题，范围外返回 400。普通服务通过 `GET /api/capabilities` 报告配置能力，客户端不得通过请求参数切换依赖。

当前测试通过依赖注入提供模型替身和手册检索器。普通服务未配置时返回 503。编号格式为 `R` 加两位数字，非法格式及路径返回 400，未登记编号返回 404。LIVE 当前关闭，合法的 LIVE 请求返回 503，不会执行回放。观测未取得时 `observedAt` 可为 null。

`POST /api/diagnoses` 的示例请求如下。

```json
{"target":"creepoj","question":"最近五分钟提交一直排队，帮我分析原因。","windowMinutes":5,"mode":"REPLAY","caseId":"R01"}
```

target 首期只允许 creepoj。question 同上。windowMinutes 默认 5，范围 1～15。mode 必填。REPLAY 只接受登记过的 caseId，禁止路径输入。LIVE 必须省略 caseId 且服务已启用真实观测，携带本地配置的 `Authorization: Bearer <token>`。不接收任何自由 SQL、命令或目标地址。

```json
{
  "code":"OK","message":"ok","requestId":"req-008",
  "data":{
    "mode":"REPLAY","caseId":"R01","status":"SUPPORTED","stopReason":"FINAL",
    "conclusion":"回放中 Worker 已停止，队列当前没有消费者。",
    "evidenceIds":["D1","T1","T2"],
    "citations":[{"id":"D1","documentId":"12","revision":1,"chunkId":"44","sourceKey":"creepoj-queue","sectionPath":"排队排障 / 消费环节","excerpt":"先核对消费者数量和 Worker 状态。"}],
    "observations":[
      {"id":"T1","tool":"getQueueStatus","status":"OK","observedAt":"2027-01-20T08:00:00Z","summary":"ready=36, unacked=0, consumers=0"},
      {"id":"T2","tool":"getServiceStatus","status":"OK","observedAt":"2027-01-20T08:00:00Z","summary":"worker=STOPPED"}
    ],
    "unknowns":["进程停止原因尚未确认"],
    "nextChecks":["查看 Worker 退出记录"],
    "usage":{"modelCalls":3,"toolAttempts":2,"elapsedMs":1800,"inputTokens":null,"outputTokens":null}
  }
}
```

状态为 SUPPORTED 或 INSUFFICIENT。stopReason 取 FINAL、MISSING_EVIDENCE、LIMIT、TIMEOUT、INVALID_EVIDENCE。能够生成部分报告时使用 HTTP 200，工具超时等通过 observations 暴露。依赖完全不可用且无法产生报告时才返回 HTTP 错误。LIVE 响应的 caseId 为 null。

### 流式进度（已实现）

两个诊断入口及业务错误均返回 `Cache-Control: no-store`。已知依赖故障且无观测时，同步返回 503。SSE 已发送响应头，无法改写 HTTP 状态，改用同一 requestId 的唯一 error 事件终止。未预期的程序异常保留同步 500 或流中 INTERNAL_ERROR。模型依赖失败前若已有观测，保留摘要并给出 MISSING_EVIDENCE，不额外请求模型。

在仓库根按 README 启动演示服务，另开 PowerShell 执行下列命令。通过标准输入传 JSON，兼容 Windows PowerShell 的引号处理。

```powershell
'{"target":"creepoj","question":"QUEUED","mode":"REPLAY","caseId":"R01","windowMinutes":5}' | curl.exe -N -H "Content-Type: application/json" --data-binary "@-" http://127.0.0.1:8091/api/diagnoses/stream
```

每条事件的 JSON 都带同一个 requestId。progress 使用 stage=RETRIEVED 和 count。observation 每个新编号一次，包含 id、tool、arguments、status、observedAt、elapsedMs（本次工具步骤耗时）与 summary。R01 真实回环记录依次为 RETRIEVED、T1 队列 ready=36 / unacked=0 / consumers=0、T2 worker=STOPPED、final OK。

参数、模式与依赖配置错误在开始前返回 400、404 或 503。流中依赖异常只返回一次脱敏 error，code 为 DEPENDENCY_UNAVAILABLE。预算耗尽或诊断超时时 final 中保留部分报告，stopReason 为 LIMIT 或 TIMEOUT。断连取消执行，不再补发结束事件。

`POST /api/diagnoses/stream` 用 Fetch 读取 SSE，复用上述一次诊断执行。先发 progress 或 observation，再恰好发送一个 final 或 error 后关闭。final 事件在 data 行携带同步响应的完整 JSON。不要同时发起一次同步请求。断连取消后续工具及模型请求，不自动重试整个诊断。

```text
event: progress
data: {"requestId":"req-008","stage":"RETRIEVED","count":3}

event: observation
data: {"requestId":"req-008","id":"T1","tool":"getQueueStatus","status":"OK","summary":"队列存在积压"}

```

流开始前沿用 HTTP 错误。开始后 error 事件的 data 为下述错误对象。只传进度和脱敏摘要，结论核验完再发送。

## 失败契约

```json
{"code":"REVISION_CONFLICT","message":"文档已更新，请重新获取当前版本","requestId":"req-009","data":null}
```

| HTTP | code | 场景 |
|---|---|---|
| 400 | INVALID_REQUEST | 参数、窗口、文件内容或模式组合非法 |
| 401 / 403 | UNAUTHORIZED / FORBIDDEN | LIVE 凭证无效或目标不被允许 |
| 404 | NOT_FOUND | 文档或回放编号不存在 |
| 409 | REVISION_CONFLICT / MODEL_MISMATCH | 导入冲突或向量空间不兼容 |
| 413 / 415 | FILE_TOO_LARGE / UNSUPPORTED_TYPE | 超限或格式不支持 |
| 503 | DEPENDENCY_UNAVAILABLE | 所需能力未配置、被关闭或服务不可用 |
| 504 | UPSTREAM_TIMEOUT | 上游超时且无法形成有效报告 |

## 本机诊断轨迹

普通模式展开报告时按 requestId 获取已保存的步骤，按 seq 展示。模型与工具次数为累计值，不逐步相加。费用和 Token 直接取终态 metrics。演示模式只展示当前 SSE 事件及计量，不请求轨迹。

仅普通入口配置专属库、重跑 --init 并显式设置 OPSPILOT_TRACE_ENABLED=true 后启用。按响应 requestId 调用 GET /api/traces/{requestId} 只读查询，不重新执行。未启用、未找到及过期返回 404。data 含 status（COMPLETE、TIMEOUT、CANCELLED、ERROR、INCOMPLETE）、stopReason 和 steps。每步记录 seq、stage、elapsedMs、累计 modelCalls 和 toolAttempts，按需包含白名单工具名、工具状态及修订号。断连清理限 750 ms，写失败仅记 TRACE_WRITE_FAILED 和随机请求 ID。只在结束时一次落库，进程崩溃可能缺整条记录。仅显示七天内数据，新写入时清理过期记录并最多保留 200 条。

## 请求计量

诊断成功响应和 SSE 终态在 data 同级增加 metrics。知识库成功响应及已进入计量流程的依赖不可用响应也带当前请求的 metrics。保留原 usage 口径。calls 分 chat、embedding（批）、rerank、tool，分别含 attempts、success、failed、cancelled、elapsedMs。cacheHits 区分 bm25 与 tool。elapsedMs 是从开始到响应组装的单调时钟差，不含网络传输，不累加重叠操作。firstEventMs 为首事件组装时间，同步诊断取最终响应时间。轨迹在落库前采样，未发事件时为 null。slowest 为耗时最长的已完成图阶段。

tokens 按 input、output、embedding 分列已知和 known、已报告次数 reported、预期次数 expected。未报告为 null，零按零计。gaps 列缺失项。仅允许服务端显式注入 Settings.prices（Prices 的 currency、tokens_per_unit、input、output、embedding、rerank_per_call）。本地工具不计费。按十进制计算，缺用量或价格则 amount 为 null。前端可在诊断结果展开查看。

## 故障与预算

诊断图总时限 30 秒，聊天最多 5 次、工具最多 4 次（单次不超过 3 秒），各阶段受剩余时限约束。HTTPX 每次请求超时设为 20 秒，查询向量含退避另限总计 20 秒。默认单次尝试。仅本机实验可注入指向回环的 Embeddings(retry_reads=True)，查询向量遇到 429、502、503、504 时等待 50 ms，时间允许才再试一次。其他异常、取消、读超时、写入、聊天、工具及 SSE 均不自动重放。调用尝试分别计入 metrics。

检索参数 allowKeywordFallback 默认 false，显式选中后仅上述临时向量故障可切换 BM25，返回真实 strategy 与 VECTOR_TEMPORARILY_UNAVAILABLE 警告。工作台仅单路检索可勾选，对比、问答和诊断不启用。无命中仍是空 hits，依赖失败默认 503，协议错误 502，模型身份冲突 409。
