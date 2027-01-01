# 文档与向量存储设计

[返回入口](../README.md) · [数据导入接口](api.md) · [检索规则](retrieval-and-agent.md)

## 持久化边界

只使用 OpsPilot 独立的 PostgreSQL 数据库和 pgvector 扩展。文档和片段分别存放，另有单行 knowledge_generation 跟踪提交代次。初始化还会创建 diagnosis_trace 表。启用轨迹后仅记录脱敏阶段与计量，详见[轨迹保留规则](api.md#本机诊断轨迹)。原始工具结果和模型消息不持久化。回放集和预期标签保存在本地测试资源中，评测输出按批次存文件。无需复制 creepOJ 的 MySQL 数据或持有写权限。

## Python 数据访问

在 backend 执行 `uv run python -m tests.database` 将在本轮独立库中实际初始化表并测试。WSL 运行方式见 README。初始化函数 `app.knowledge.store.initialize(engine, embed)` 先校验显式维度与探测向量，再渲染 sql/init.sql，检查已有列的实际维度。不要直接执行模板。应用启动不自动建表或清库。写入前按 16 个片段一批嵌入，pipeline_key 包含维度、模型标识、文件格式、600/80 分块规则与处理版本。小库用短表锁保护空库首次写入的模型校验。测试固定三维仅用于协议和事务。

使用 SQLAlchemy 2 的异步会话配合 psycopg 和 pgvector 类型映射。写入以一次文档替换为事务边界，读事务使用同一连接完成需要一致快照的查询。并发任务各用独立会话。把数据库结果转换成普通数据对象后释放连接，再等待模型。

## knowledge_document

一行对应一次成功导入后可见的当前文档。只保留最新内容。

| 字段 | 类型 | 约束与语义 |
|---|---|---|
| id | BIGINT IDENTITY | 主键，API 按字符串返回 |
| source_key | VARCHAR(128) | 非空唯一，服务内逻辑名，禁止当路径使用 |
| title | VARCHAR(200) | 非空，列表展示名 |
| content | TEXT | UTF-8 规范化原文，方便重新切分 |
| content_hash | CHAR(64) | 规范化正文的 SHA-256 十六进制摘要，仅用于判重 |
| pipeline_key | VARCHAR(255) | 分块规则、Embedding 模型及维度的组合标识 |
| revision | INTEGER | 从 1 开始，覆盖导入时递增 |
| created_at / updated_at | TIMESTAMPTZ | 非空，统一按 UTC 返回 |

## knowledge_chunk

| 字段 | 类型 | 约束与语义 |
|---|---|---|
| id | BIGINT IDENTITY | 主键，重建后分配新 ID |
| document_id | BIGINT | 非空，外键关联文档，删除时级联 |
| ordinal | INTEGER | 非空，从 0 开始，同文档内唯一 |
| section_path | TEXT | 非空，Markdown 标题路径，纯文本回退到文档标题 |
| body | TEXT | 非空，可独立引用的片段 |
| embedding | vector(d) | 非空，d 在引入模型时确定，整库统一 |
| created_at | TIMESTAMPTZ | 非空 |

约束使用 `UNIQUE(document_id, ordinal)` 和 `CHECK (ordinal >= 0)`。初期不增加近似索引。建表脚本见 [init.sql](../backend/sql/init.sql)，文档中的 `d` 是占位符，不能原样执行。

## 一致性与失败恢复

1. 读取 `sourceKey` 对应文档的当前修订号。规范化换行，去除 BOM，保留大小写、代码缩进与文件内空白。摘要、处理参数和标题完全相同则返回 `UNCHANGED`。标题影响检索内容，标题变更也按重新导入处理。
2. 在事务外切分，分批生成向量，校验数量、有限数值、非零范数和维度。无有效片段、维度不符、部分失败时放弃本次写入。
3. 短事务内首次导入依赖唯一键防重。覆盖使用 `WHERE id = ? AND revision = ?` 更新并递增修订号，再删除旧片段、批量插入新片段。任何一步失败整体回滚。冲突返回 409，由调用者重新读取后决定是否重试。
4. 删除要求提交当前修订号。并发覆盖时旧请求不能误删新版。单次查询使用同一只读快照，返回片段 ID、文档 ID、修订号、标题路径和引用摘录，避免答复引用已被替换的片段。
5. 查询向量在只读事务外生成。两路检索所需 SQL 放在同一短 `REPEATABLE READ` 事务内，取回候选和小规模语料后退出事务，再做文本计分与重排。单次调用内使用取出的内容，不二次按 ID 读新版。

## 模型变更

以一次探测结果核对实际向量长度，记录模型标识和维度。禁止猜测固定为 768、1024 或 1536。即使维度相同，不同模型的向量也不能直接混排。变更模型先在隔离库验证整库重建，再切换。首版检测到模型配置与库中不一致就拒绝向量写入及混合搜索，保留显式关键词搜索。

## 查询示意

以下为参数化检索的形态，查询向量由服务端生成，使用已校验的向量参数绑定。表中只存当前可见片段。

```sql
SELECT c.id, c.document_id, d.revision, d.title, c.section_path, c.body,
       c.embedding <=> CAST(:queryVector AS vector) AS distance
FROM knowledge_chunk c
JOIN knowledge_document d ON d.id = c.document_id
ORDER BY distance ASC, c.id ASC
LIMIT :candidateLimit;
```

距离越小越靠前。若后续使用近似索引，先检查查询计划和召回变化。参考 [pgvector 使用说明](https://github.com/pgvector/pgvector)。

## 最小集成测试

- 同文档重复导入，文档 ID、修订号和片段数不变。
- 两个请求基于同一旧版覆盖，最多一个写入成功，另一个收到冲突。
- 批量写入中途异常，旧版仍完整可检索。删除成功后两路检索均无旧记录。
- 模型切换、向量维度错误、空内容都不能生成可见的半成品。

## 关键词快照升级

停掉旧写入进程，按 README 配置同一专属库和向量服务，在 backend 重跑 `uv run python -m app.main --init`。幂等创建 knowledge_generation 单行表，保留既有文档及向量。用文档列表和 BM25 核对原版本，随后只用新版应用写入。写入与删除在同一事务递增代次，绕过应用的直接 SQL 写入不在支持范围内。

每个 Knowledge 仅保留一个索引，键含表 OID、分词版本和代次。默认限 200 万索引输入字符，超出只供当次使用，限制不等于进程字节上限。REPEATABLE READ 同时决定向量候选和索引版本。冷启动合并相同构建，离开事务再分词。

## 覆盖时的向量复用

相同 pipeline_key 下通过文档主键与旧 revision 读取路径、正文和向量。精确匹配实际编码输入，标题作为片段路径时参与匹配。旧管线不符则全量编码，模型或维度冲突仍拒绝。原序重建片段，不复用证据编号。

隔离库 db_documents.py 的多节样本含重复项。新增、原样重传、修改中间节、首部插入、修改路径、删除一节，改动前各编码 4、0、4、5、5、4 条，改后为 3、0、1、1、1、0。五批降至四批，少编码 16 条，四次替换额外读取 4+4+5+5 条旧片段。逐项对照合成向量全量重算，不能据此推算真实服务费用。
