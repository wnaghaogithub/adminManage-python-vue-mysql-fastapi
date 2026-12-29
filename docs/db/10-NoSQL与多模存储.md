# 第 10 章 NoSQL 与多模存储

## 10.1 Redis（内存 KV，事实标准）

- **数据结构**：String、Hash、List、Set、ZSet（Sorted Set）、Bitmap、HyperLogLog、GEO、Stream。
- **底层编码**：SDS、listpack/ziplist、skiplist（ZSet）、intset、hashtable。
- **持久化**：RDB（快照，恢复快、可能丢数据）+ AOF（追加日志，`always/everysec/no`，可重写）+ 混合持久化。
- **过期删除**：惰性删除 + 定期删除；**淘汰策略**（`maxmemory-policy`：noeviction / allkeys-lru / volatile-lru / allkeys-lfu 等）。
- **高可用**：主从复制 + **Sentinel 哨兵**（自动故障转移） / **Cluster 集群**（16384 槽位分片）。
- **分布式锁**：`SET key value NX PX` + Lua 校验释放；Redlock 的争议。
- 适合：缓存、会话、计数、排行榜、分布式锁、消息队列（Stream/Pub-Sub）。**不适合**：复杂查询、强事务、海量数据持久存储。

## 10.2 MongoDB（文档型）

- BSON 文档，无固定 schema（仍建议约定）。
- 集合、索引（单列、复合、文本、TTL、地理、部分索引）。
- 复制集（Replica Set，主从 + 选举，最终一致读）、分片集群（Shard Key）。
- 聚合管道（`$match`、`$group`、`$lookup` 等）。
- 适合：半结构化数据、内容管理、快速迭代。

## 10.3 HBase / Cassandra（宽列）

- 基于 LSM 与列族；海量写入、稀疏列、按 RowKey 查询。
- HBase 依赖 HDFS + ZooKeeper；Cassandra 去中心化 P2P（一致性可调）。
- 适合：日志、时序写入、超大规模 KV 查询（按 RowKey）。

## 10.4 Elasticsearch（搜索）

- 倒排索引 + 分词 + 相关性打分（BM25）。
- 近实时（NRT）、索引分片副本、映射（Mapping）、聚合分析。
- 常与 MySQL 搭配：**MySQL 做真相源，ES 做检索视图**（Canal/CDC 或 MQ 同步）。
- **不做事务型主库**。

## 10.5 时序数据库

- 时间戳索引 + 列式压缩 + 降采样 + 保留策略；InfluxDB / TimescaleDB / Prometheus / TDengine。
- 适合：监控指标、IoT。

## 10.6 图数据库

- 节点、边、属性；Cypher/Gremlin；适合关系网络（社交、风控、知识图谱、推荐）。
- Neo4j、NebulaGraph。

## 10.7 向量数据库

- 存储 embedding，按相似度（余弦/内积/L2）做 ANN 检索（HNSW、IVF、PQ）。
- Milvus、Chroma、Qdrant、pgvector、Faiss。
- 典型：RAG 检索、语义搜索、推荐。

## 10.8 选型速查表

| 需求 | 候选 |
|---|---|
| 业务主数据、事务 | MySQL / PostgreSQL |
| 缓存、会话、计数、排行榜 | Redis |
| 文档/半结构化 | MongoDB、JSONB |
| 全文检索 | ES |
| 海量写入/按 key 查 | HBase、Cassandra |
| 复杂关系/图遍历 | Neo4j、NebulaGraph |
| 监控时序 | Prometheus、InfluxDB、TimescaleDB |
| 实时分析/报表 | ClickHouse、Doris、StarRocks |
| 向量语义检索 | Milvus、Chroma、pgvector |
| 强一致分布式 SQL | TiDB、CockroachDB、OceanBase |

> **自检**：Redis 持久化与高可用方案？ES 与 MySQL 的关系？LSM 与 B+ 树的取舍？CAP 在 Redis 主从/ES 中的体现？