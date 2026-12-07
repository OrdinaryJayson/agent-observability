# Agent 执行轨迹回归诊断

这项功能回答一个问题：同一个 Agent 工作流发布新版本后，哪些相同输入变慢了，轨迹里的哪些事件能解释变化？诊断对象是工作流执行本身。已有的「版本变更与影响」是另一项业务扩展示例。

## 启动与演示

按[部署指南](26-deployment.md)安装依赖、配置 `.env`、启动 PostgreSQL。以下 PowerShell 命令在仓库根目录执行；API 和 Worker 分别保留一个终端，两者使用同一个数据库连接串。

```powershell
# 终端 1：将迁移执行到 009，然后启动 API
Set-Location backend
.venv/Scripts/python.exe -m app.migrate
.venv/Scripts/python.exe -m app
```

```powershell
# 终端 2：独立 Worker 消费持久化队列
Set-Location backend
.venv/Scripts/python.exe -m app.worker --worker-id regression-demo
```

```powershell
# 终端 3：前端，默认 API 端口 8000
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

访问 `http://127.0.0.1:5173/#/regression`。如果 API 和前端改用其他端口，Vite 的 `VITE_API_BASE_URL` 或 `VITE_V2_API_BASE_URL` 应指向对应 API，同时调整后端 `CORS_ORIGINS`。点击顶部「回归诊断」默认打开最近完成的批次，有数据时无需点击生成按钮。首次使用空库会自动提交一份演示任务；并发打开使用同一幂等键。Worker 通常在约一分钟内完成 48 条运行，页面边运行边更新。建议在课堂前至少打开一次，确认首批已完成。

1. 查看已完成的演示批次。需要复跑时再点击「运行演示批次」。系统固定 24 个输入种子，每个种子分别发给基线版本和候选版本，共生成 48 条持久化运行。基线与候选共享输入，候选的 `search_b` 在 6 个固定种子上首次失败并恢复，`search_a` 也变慢但通常没有挡住合并。
2. 在「诊断概览」对照执行 P95、排队 P95 和成功数。选中 `search_b`，从候选轨迹链接直接打开失败事件，核对失败尝试、退避与下一次尝试。切换到 `search_a` 查看只有节点耗时上升、合并等候未增加的对照。
3. 在证据表点击「从 Journal 重建」，核对重建指标使用的 Journal 序号、节点数和一致性。在「配对运行」可查看任意一对的两条完整轨迹。
4. 在「数据库证据」打开三档实测。展示查询结果一致、读取延迟降低，再交代写入和空间成本。整段现场演示可控制在约 3 分钟。

如果工作台能打开，但回归诊断显示「暂无对照批次」并报请求失败，先检查 [回归 API](http://127.0.0.1:8000/api/v4/regression)。`/health` 成功但这个接口返回 404，说明端口上可能仍在运行旧版后端。确认进程属于本项目后，用当前分支重新启动 API；已有批次保存在 PostgreSQL 中，无需重新生成。

自选批次支持已发布的同工作流两版本，网页按输入数生成 `1…N`，API 接受最多 64 个互不重复的整数种子。同一幂等键和同一请求重复提交返回同一批次；修改请求需使用新键。当前输入是受控模拟器种子，运行不依赖模型密钥；实验室模型调用可以独立作为外部验证。

## 数据库中实际增加了什么

| 数据结构 | 用途 |
| --- | --- |
| `regression_batches`、`regression_pairs` | 固定两个版本，以及输入种子与两条实际运行的对应关系。两表写入后不可修改。 |
| `regression_node_facts` | 按 `(run_id, node_key)` 存一条节点指标，通过外键回指源 Span、运行摘要和终态 Journal 序号。 |
| 共用的 PostgreSQL 聚合 | 根据实际 `DEPENDS_ON`、节点尝试和事件投影，生成节点历时、失败数、退避及直接合并等待。明细对照查询和 Journal 重建复用聚合口径。 |

对于正常完成投影的配对运行，Worker 的最后一次事务同时写入 Journal、原有轨迹投影、摘要与节点指标。任一写入失败，整批回滚；同一末批重送仍只有一份结果。重建时按已有运行的 Journal 重新聚合；指标缺失或不一致时，在事务内修复，并留下审计记录。

执行与排队 P95 使用双成功的配对，成功率另外展示。尾延迟标签要求批次结束且至少有 20 对双成功样本；执行 P95 增幅至少为 `max(30 ms, 基线 P95 × 15%)` 才触发。节点比较要求两边同名键、同类型、同名、同角色定义和相同的直接边；节点参数可变，以便比较策略调参。节点历时是首次尝试开始至最后一次尝试结束的墙钟时间，包含其间的退避。合并证据来自实际汇合边：候选节点最后完成，且其历时与领先第二分支的时间差较基线都增加约 20 ms 以上。这是直接合并节点的观察结果，不是任意工作流的全局因果结论。

## 回归诊断的读一致性实验

配对列表、批次统计和节点指标由多条 SQL 查询组成。验收规则是：**同一次诊断使用同一份快照；刷新时才读取新的提交。** Worker 仍把 Journal 末批、轨迹、运行摘要和节点指标原子提交。查询端在 `regression.inspect()` 中复用 `read_snapshot()`，将 `REPEATABLE READ` 限定在一次诊断读取内。

测试用同一工作流的两个版本、同一种子（42）各生成一对运行。先完成基线，再让读连接查出候选为 `RUNNING`。测试在配对列表 SQL 之后触发真实 Worker 执行候选，等另一连接确认终态已提交，读连接才继续查统计。两组运行使用同一套查询，只切换读隔离级别，无需靠等待固定时长来碰撞时序。

| PostgreSQL 16.14 实测 | 响应里的候选状态 | 已完成对数 | 诊断节点数 |
| --- | --- | ---: | ---: |
| `READ COMMITTED` 对照 | `RUNNING` | 1 / 1 | 3 |
| `REPEATABLE READ` 项目路径 | `RUNNING` | 0 / 1 | 0 |
| Worker 提交后刷新（新事务） | `SUCCESS` | 1 / 1 | 3 |

两组的新事务均读取到完整终态。本次实测在两个候选 Run 中，`run.finished`、摘要和节点指标分别对齐到各自 `seq=31`。对照组只读取到已提交的数据，但同一个响应混入了提交前后的结果。项目路径在请求内保留旧快照，允许短暂滞后，换取状态与指标一致。如果以后把诊断改成一条 SQL，也可以用语句级快照解决这个时序问题。本实验使用受控执行验证读取正确性，不调用模型，不用于性能测量。隔离级别的语义见 [PostgreSQL 16 文档](https://www.postgresql.org/docs/16/transaction-iso.html#XACT-REPEATABLE-READ)。

在仓库根目录复跑。专用库首次需创建一次；测试会清空该库的测试表，自动执行项目迁移。以下命令沿用项目 PostgreSQL 连接配置，只替换库名，不在终端打印口令。

```powershell
docker compose up -d db
# 等 pg_isready 成功；已有空闲专用库时跳过 createdb。
docker compose exec -T db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" -T template0 agent_snapshot_v2_test'
$env:TEST_DATABASE_URL = & backend/.venv/Scripts/python.exe -c 'import sys; sys.path.insert(0, "backend"); from sqlalchemy import make_url; from app.core.config import database_url; print(make_url(database_url()).set(database="agent_snapshot_v2_test").render_as_string(hide_password=False))'
New-Item -ItemType Directory -Force backend/var | Out-Null
$env:REGRESSION_SNAPSHOT_EVIDENCE = Join-Path $PWD 'backend/var/read-snapshot-local.json'
backend/.venv/Scripts/python.exe scripts/test_backend.py -s tests/backend_v2/test_regression_snapshot.py
```

[本次原始结果](../reports/regression/read-snapshot.json)含批次和运行 ID、两种隔离级别的响应，以及终态核对；复跑会生成新 ID。答辩时可在第 7 页先指出对照组的 `RUNNING` 和 `1 / 1` 同时出现，再解释「写端一起提交，读端一次请求固定一个快照」。本次复现脚本由 Codex 编写并执行。若小组自行复跑，可保留自己的 JSON，并按实际验收工作陈述贡献。

## PostgreSQL 对照实验

| 输入对 | Span | 明细查询 P50 / P95 (ms) | 指标表 P50 / P95 (ms) | 增量写入 P50 (ms/Run) | 指标表及索引 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 1,025 | 64.96 / 71.57 | 8.36 / 10.28 | 2.99 | 208 KiB |
| 2,000 | 20,500 | 347.95 / 403.41 | 59.38 / 70.78 | 3.25 | 3,136 KiB |
| 10,000 | 102,500 | 2,436.01 / 2,985.88 | 352.48 / 393.13 | 3.03 | 15,512 KiB |

本机 PostgreSQL 16.14，使用隔离库中的合成临时表对比明细聚合和第一版指标查询。每档预热 3 次，正式测量 15 次，组内随机交换执行顺序，对每组完整结果做哈希核对。读取时间包含客户端读取与哈希；增量写入包含聚合、索引和外键校验，不含 WAL 与提交。数据证明当前查询和工作负载的取舍，不能外推为生产吞吐或其他查询的提速比例。

首次创建独立实验库（用户名使用 `.env` 的 `POSTGRES_USER`），随后从仓库根目录运行：

```powershell
docker compose exec -T db createdb -U agent_user agent_observability_regression_lab
$env:PYTHONPATH = 'backend'
$env:REGRESSION_LAB_DATABASE_URL = backend/.venv/Scripts/python.exe -c "from sqlalchemy import make_url; from app.core.config import database_url; print(make_url(database_url()).set(database='agent_observability_regression_lab').render_as_string(hide_password=False))"
backend/.venv/Scripts/python.exe scripts/regression/benchmark.py --output reports/regression/benchmark.json
```

完整报告保存在 `reports/regression/benchmark.json`，包含每次测量、哈希及 `EXPLAIN (ANALYZE, BUFFERS)` 的计划。主档实验建议在演示空闲时复跑，避免同机 Worker 给测量和演示引入资源争用。

## 回归查询的执行计划优化

节点统计原先将两版的指标合并到 CTE `node_source`，再扫描两次。PostgreSQL 16 对多次引用的普通 CTE 默认物化，在 `CteScan` 中用 `work_mem` 作为 `tuplestore` 的内存预算。夹具中即便已执行 `ANALYZE`，原计划仍把基线侧过滤后的 60,000 行估成 1,500 行。万对场景在 4 MB 下有两次 `external merge` 和分批哈希。临时块计数取执行计划根节点，包含子节点，避免重复相加。

节点统计现在直接按配对关联两侧的 `run_summaries` 和 `regression_node_facts`。`SUCCESS` 和对应 `journal_seq` 约束每侧读到的指标，`node_key` 筛选同时作用于两侧。优化器可用基表统计和现有主键，并只向后传递聚合用到的列。精确 `percentile_cont`、重试、失败和合并等待共用原有聚合表达式。

| 输入对 | `work_mem` | 原方案 P50 | 仅内联 `node_source` P50 | 直接连接 P50 | 原方案 → 直接连接临时写入块 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 24 | 4 MB | 5.18 ms | 7.18 ms | 3.66 ms | 0 → 0 |
| 10,000 | 4 MB | 352.04 ms | 277.93 ms | 99.47 ms | 2,868 → 0 |
| 10,000 | 16 MB | 452.91 ms | 326.63 ms | 128.40 ms | 0 → 0 |

以上三组使用同一份 102,746 Span 夹具。每组三次预热、十五次正式测量，变体顺序随机，计时包含 SQL 执行和客户端取回结果。独立采集 `EXPLAIN (ANALYZE, BUFFERS, SETTINGS, TIMING OFF, FORMAT JSON)`，关闭 JIT，使用自定义计划。所有轮次结果逐字段比对，并验证候选失败、两侧 Journal 序号过期、单侧缺失节点和空节点筛选。工作台的单批 API 上限为 64 对，万对场景用于压力实验。

沿用上节的 `REGRESSION_LAB_DATABASE_URL`，从仓库根目录复现。已保存的 [执行计划与样本](../reports/regression/query-plan.json) 含三条 SQL、完整结果、临时块和运行参数。

```powershell
backend/.venv/Scripts/python.exe scripts/regression/benchmark_query_plan.py --output reports/regression/query-plan.json
```
