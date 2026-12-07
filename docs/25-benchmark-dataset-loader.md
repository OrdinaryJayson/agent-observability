# 标准 BENCH 数据集加载与回归演示

「回归诊断」读取业务库里的配对运行与轨迹。顶部入口会自动选中最近完成的批次，并优先展示合并等待增加的节点。空库首次打开诊断概览时，浏览器使用固定幂等键提交一批受控模拟任务；Worker 保存运行结果后，刷新或重新进入直接复用。已有批次与手动复跑都可通过批次选择器查看。

「数据库实验」中的 BENCH 是独立的数据源。它用固定种子生成 PostgreSQL 查询与索引实验所需的离线轨迹，数据装载在独立 `*_lab` 库中。网页只登记元数据、查看状态和提交实验；不会把百万条记录发送到 HTTP API。

## 启动与加载

1. 启动 [部署指南](26-deployment.md)所述的 PostgreSQL 服务。从仓库根目录创建独立实验库（仅首次）：

   ```powershell
   docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" agent_observability_course_lab'
   ```

2. 在 API、实验 Worker 和数据生成器所在的各终端配置相同的实验库。以下命令从 `backend` 目录运行，连接字符串仅写入进程环境。

   ```powershell
   $env:EXPERIMENT_ENABLED = 'true'
   $env:EXPERIMENT_DATABASE_URL = & .venv/Scripts/python.exe -c 'from sqlalchemy import make_url; from app.core.config import database_url; print(make_url(database_url()).set(database="agent_observability_course_lab").render_as_string(hide_password=False))'
   ```

3. 用迁移所有者运行 `.venv/Scripts/python.exe -m app.lab.bootstrap` 初始化隔离库模板。然后启动 API (`-m app`)、轨迹 Worker (`-m app.worker --worker-id course`) 和实验 Worker (`-m app.lab.worker --runner-id course-lab`)。后两者职责不同；不运行实验 Worker 不会影响已保存的回归结果。
4. 在已配置实验库的生成器终端运行：

   ```powershell
   $env:PYTHONPATH = (Get-Location).Path
   .venv/Scripts/python.exe ../scripts/v2/generate_dataset.py --base-url http://127.0.0.1:8000/api/v2 --profile BENCH_100K --seed 42 --state-file ./var/bench-100k-state.json
   ```

   API 使用其他端口时改 `--base-url`。`BENCH_1M` 使用单独的状态文件。若记录校验失败并进入 `FAILED`，修正问题后使用新状态文件重新登记；若只是响应丢失或实验锁被占用，使用原状态文件重试。

## 写入和校验

- 先在业务库登记 `BUILDING`，然后在隔离库创建该 UUID 的 schema。分批 `COPY` 使用固定列白名单，子记录的 `run_id` 由 Loader 从外层补充。保留原五表外键、约束与索引，同时在隔离区持久化 `span_links`，业务库迁移不变。
- 数据和 schema 同属一个实验库事务，失败时一起回滚，并在主库记录失败状态和审计理由。装载与实验布局修改使用 PostgreSQL advisory lock 互斥，相同清单的并发重试由行锁序列化。
- 从 PostgreSQL 独立计数，再按生成器的稳定 Run 顺序以有界游标重构 Span、事件和依赖边，核对规范 SHA-256。`finalize` 重新回读，提交的计数和摘要一致才发布 `READY`。重复提交同一已验证清单返回现有结果。
- 当前只认证 `BENCH_100K` / `BENCH_1M` 标准生成器，不将离线 BENCH 认证为在线 DEMO 或 LOAD 数据。

## 实机证据

- 本地 `BENCH_100K` 已通过 SQL 回读，含 200 个 Run、100,000 Span、100,000 事件、98,000 条依赖边。以该数据实际执行 JSONB GIN 对照：`no_gin`、`gin_ops`、`gin_path_ops` 三案，合计 54 份样本（3 次预热和 15 次正式测量 × 3），结果正确性全部通过。
- 此次查询 P50 为 55.29 / 30.24 / 30.21 ms，P95 为 80.17 / 41.82 / 44.60 ms，顺序同上。仅适用于本机本次测试条件，实验页可导出原始样本和计划。
- 本地 `BENCH_1M` 也已通过完整加载和 SQL 回读，含 2,000 个 Run、1,000,000 Span、1,000,000 事件、980,000 条依赖边，登记为 `READY`。这次验证的是百万档装载与一致性，未重跑百万档完整实验矩阵。
- 本机工作台可直接打开[回归诊断](http://127.0.0.1:5173/#/regression)或[保存的 GIN 实验](http://127.0.0.1:5173/#/experiments?id=124b8ce3-17b1-43a8-a2c7-7db20f0edeef)。浏览器已核对导航复用 24 对已完成运行，点击入口没有重新提交演示任务。
