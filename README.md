# Agent 执行轨迹观测与回归诊断

这是暨南大学研究生数据库课程项目。系统记录 AI Agent 工作流的执行过程，沿依赖图定位失败与重试，并用同一批输入找出新版本变慢的节点。工作流、执行事件、诊断指标和实验结果保存在 PostgreSQL。

[部署和启动](docs/26-deployment.md) · [课堂汇报与答辩材料](reports/README.md) · [项目导览](docs/19-project-guide.md) · [回归诊断与实验方法](docs/23-agent-regression.md)

## 运行项目

使用 Python 3.11、Node.js 22 和 PostgreSQL 16。Docker Compose 启动数据库，API、执行 Worker 与 Vue 工作台分别运行。详细命令、两个平台的环境配置、初次导入和故障排查见 [部署和启动指南](docs/26-deployment.md)。

服务启动后，从 [回归诊断](http://127.0.0.1:5173/#/regression) 进入。导入仓库附带的离线采集记录，可以恢复答辩中的 **24 对 Qwen 实测**和 **Q24 超时案例**。空库可直接提交受控对照批次，由本地 Worker 执行。两种方式都无需连接实验室模型服务。

![回归诊断工作台](reports/dataset-loader/regression-default.png)

## 项目实现

| 模块 | 可以查看或执行的操作 | 主要代码 |
| --- | --- | --- |
| 工作流与运行 | 发布不可变版本，绑定 Agent，排队、取消和重跑 | [工作流服务](backend/app/services/v2_workflows.py) · [运行与租约](backend/app/services/v2_runs.py) · [执行 Worker](backend/app/worker/__main__.py) |
| 轨迹分析 | 查看和拖动依赖图节点，切换时间线，定位错误事件，重放 Journal，检索和对比运行 | [轨迹工作台](frontend/src/v2/TraceV2Page.vue) · [Journal 写入与投影](backend/app/services/v2_journal.py) · [搜索接口](backend/app/api/v2_search.py) |
| 版本回归 | 以相同输入配对运行，比较 P95、节点耗时和汇合等待，跳回原始 Span | [诊断页](frontend/src/regression/RegressionPage.vue) · [回归服务](backend/app/services/regression.py) · [指标 SQL](backend/app/services/regression_facts.py) |
| 数据库实验 | 加载 10 万或 100 万 Span，核对数据集，查看原始执行计划和索引对照 | [数据集加载器](backend/app/lab/loader.py) · [实验工作台](frontend/src/v2/ExperimentsPage.vue) · [实验脚本](scripts/regression/) |
| 版本变更与影响 | 查询引用某个业务规则版本的用例，并定向重跑受影响的用例 | [扩展案例与验收](docs/22-v3-delivery.md) |

## 数据库设计与验证

```mermaid
flowchart LR
    A[发布的工作流版本] --> B[Run 与执行队列]
    B --> C[追加 Journal]
    C --> D[Span、事件和依赖边]
    C --> E[运行摘要与节点指标]
    F[批次与输入配对] --> B
    F --> G[回归诊断]
    E --> G
    G --> D
```

- **关联与约束。** 用主外键把工作流版本、Run、Span 和依赖边串起来。`regression_pairs` 固定相同输入的两次运行。身份、状态和查询维度用关系列，工作流定义和扩展属性用 JSONB。[v2 数据库设计](docs/14-v2-database-design.md) · [回归迁移](database/migrations/009_regression.sql)
- **写入与读取的一致性。** Worker 的终态事务原子写入 Journal、轨迹、摘要和节点指标。一次诊断在 `REPEATABLE READ` 中读取配对列表、统计与节点指标。受控交错实验复现了不同隔离级别下的读结果。[实验说明](docs/23-agent-regression.md#回归诊断的读一致性实验) · [原始记录](reports/regression/read-snapshot.json)
- **为回归查询预聚合。** `regression_node_facts` 保存每个 Run 的每个节点一行指标，保留代表 Span 和 Journal 水位。约 10 万条 Span 的隔离实验中，查询 P50 从 2,436.01 ms 降至 352.48 ms，校验结果一致。每个 Run 的额外处理 P50 为 3.03 ms，指标表及索引约 15.15 MiB。写入计时范围为聚合及写入操作，不含 WAL 与提交。[测量口径](docs/23-agent-regression.md#postgresql-对照实验) · [原始样本](reports/regression/benchmark.json) · [SQL 改写与执行计划](reports/regression/query-plan.json)

## 仓库目录

| 路径 | 内容 |
| --- | --- |
| [`frontend/`](frontend/) | Vue 3、TypeScript、Vite，页面组件及浏览器测试 |
| [`backend/`](backend/) | FastAPI、SQLAlchemy、Worker、轨迹服务及后端测试 |
| [`database/`](database/) | PostgreSQL 迁移、约束及角色权限 |
| [`contracts/v2/`](contracts/v2/) | API 和执行协议的共享样例 |
| [`scripts/`](scripts/) | 采集导入、模拟数据、测试和实验复现 |
| [`docs/`](docs/) | 数据模型、接口契约、开发协作与历次交接 |
| [`reports/`](reports/) | 最终 PPT、答辩手册、采集数据、实验原始文件和截图 |

从 [部署和启动指南](docs/26-deployment.md#测试) 运行后端测试、前端 TypeScript 检查及生产构建。项目按本地课程环境交付。旧版设计文档和成员阶段验收保留在 `docs/`，最终回归机制以第 23 号文档、迁移与代码为准。
