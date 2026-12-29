# Agent 执行轨迹观测与回归诊断

这是暨南大学研究生数据库课程项目。系统记录 AI Agent 工作流的执行过程，沿依赖图定位失败与重试，并用同一批输入找出新版本变慢的节点。工作流、执行事件、诊断指标和实验结果保存在 PostgreSQL。


## 项目实现

| 模块 | 可以查看或执行的操作 | 主要代码 |
| --- | --- | --- |
| 工作流与运行 | 发布不可变版本，绑定 Agent，排队、取消和重跑 | [工作流服务](backend/app/services/v2_workflows.py) · [运行与租约](backend/app/services/v2_runs.py) · [执行 Worker](backend/app/worker/__main__.py) |
| 轨迹分析 | 查看和拖动依赖图节点，切换时间线，定位错误事件，重放 Journal，检索和对比运行 | [轨迹工作台](frontend/src/v2/TraceV2Page.vue) · [Journal 写入与投影](backend/app/services/v2_journal.py) · [搜索接口](backend/app/api/v2_search.py) |
| 版本回归 | 以相同输入配对运行，比较 P95、节点耗时和汇合等待，跳回原始 Span | [诊断页](frontend/src/regression/RegressionPage.vue) · [回归服务](backend/app/services/regression.py) · [指标 SQL](backend/app/services/regression_facts.py) |
| 数据库实验 | 加载 10 万或 100 万 Span，核对数据集，查看原始执行计划和索引对照 | [数据集加载器](backend/app/lab/loader.py) · [实验工作台](frontend/src/v2/ExperimentsPage.vue) · [实验脚本](scripts/regression/) |
| 版本变更与影响 | 查询引用某个业务规则版本的用例，并定向重跑受影响的用例 | [影响分析服务](backend/app/services/v3_impact.py) |

数据库结构见 [迁移脚本](database/migrations/)，接口契约与测试样例见 [contracts](contracts/)。回归查询使用节点预聚合表，在同一可重复读事务中读取汇总与配对明细。

## 部署和启动

### 1. 安装与配置

需要 Git、可以运行容器的 Docker Compose、Python 3.11、Node.js 22 和 npm。先运行 `docker info` 确认容器引擎可用。从命令行克隆并进入仓库：

```text
git clone https://github.com/OrdinaryJayson/agent-observability.git
cd agent-observability
```

首次配置时复制环境模板。在仓库根目录的 `.env` 填写 `POSTGRES_PASSWORD`，其他项可先用默认值。如果沿用已有数据库，保留原密码和端口。`DATABASE_URL` 留空时，后端从 `POSTGRES_*` 生成连接。前端的 `VITE_API_BASE_URL` 指向 API 的 `/api/v1`，页面会从它推导其他版本的接口地址。

Windows PowerShell：

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path frontend/.env.local)) { Copy-Item frontend/.env.example frontend/.env.local }
# 填写根目录 .env 的 POSTGRES_PASSWORD 后执行以下命令
py -3.11 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.lock
npm --prefix frontend ci
docker compose up -d --wait db
```

如果 `py -3.11` 不可用，可用 `python --version` 确认版本后运行 `python -m venv backend/.venv`。如果 PowerShell 拦截 `npm.ps1`，将命令里的 `npm` 换为 `npm.cmd`。

macOS/Linux：

```bash
test -f .env || cp .env.example .env
test -f frontend/.env.local || cp frontend/.env.example frontend/.env.local
# 填写根目录 .env 的 POSTGRES_PASSWORD 后执行以下命令
python3.11 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements-dev.lock
npm --prefix frontend ci
docker compose up -d --wait db
```

### 2. 迁移及启动应用

分别打开三个终端，从仓库根目录运行。下例为 PowerShell，macOS/Linux 将 `.venv/Scripts/python.exe` 换为 `.venv/bin/python`。

```powershell
# 终端一 · 迁移并启动 API
cd backend
.venv/Scripts/python.exe -m app.migrate
.venv/Scripts/python.exe -m app
```

```powershell
# 终端二 · 消费持久化执行队列
cd backend
.venv/Scripts/python.exe -m app.worker --worker-id course
```

```powershell
# 终端三 · 启动工作台
cd frontend
npm run dev
```

| 入口 | 本机地址 |
| --- | --- |
| 运行总览 | [127.0.0.1:5173](http://127.0.0.1:5173/) |
| 回归诊断 | [127.0.0.1:5173/#/regression](http://127.0.0.1:5173/#/regression) |
| API 状态 | [127.0.0.1:8000/health](http://127.0.0.1:8000/health)，应返回 `{"status":"ok"}` |
| OpenAPI | [127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) |

### 3. 导入离线数据（可选）

在 `app.migrate` 成功之后，打开第四个终端并在仓库根目录执行。导入直接写入 `.env` 指定的数据库。先导入，再打开浏览器的回归页，可以直接看到对应实测批次。重复使用同一文件和倍数会返回原批次。

```powershell
$env:PYTHONPATH = (Resolve-Path backend).Path
$sample = 'reports/regression/data/qwen-measured-20261206.ndjson'
backend/.venv/Scripts/python.exe -X utf8 scripts/regression/import_model_runs.py $sample --multiplier 5
backend/.venv/Scripts/python.exe -X utf8 scripts/regression/seed_model_failures.py $sample
```

```bash
export PYTHONPATH="$PWD/backend"
sample=reports/regression/data/qwen-measured-20261206.ndjson
backend/.venv/bin/python -X utf8 scripts/regression/import_model_runs.py "$sample" --multiplier 5
backend/.venv/bin/python -X utf8 scripts/regression/seed_model_failures.py "$sample"
```

- 在 **回归诊断 → 诊断概览** 查看 24 对实测运行。选中 `review` 检查节点证据，在下方找 `Q18` 比较两侧耗时，再打开实际 Span。回归计算使用同输入的 48 条实测运行。
- 在 **运行中心 → FAILED** 找到 `Q24` 且错误提示为「提炼材料 B 调用超时」的运行，打开轨迹并点击「定位首次失败」。这是 12 条受控故障注入轨迹中的一条。

实测文件包含 48 次运行。倍数 5 额外生成 192 次重采样运行，回归配对统计仅使用实测记录。空库也可通过工作台提交受控批次，由执行 Worker 处理。

## 数据库实验

回归诊断的「数据库证据」页读取 [基准结果](reports/regression/benchmark.json)。如需独立运行索引实验，请按以下步骤配置隔离库。

1. 启动 上文的 PostgreSQL 服务。从仓库根目录创建独立实验库（仅首次）：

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

## 测试

从仓库根目录创建各自的测试数据库。这些库供测试夹具清理和重建。

```powershell
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" "${POSTGRES_DB}_test"'
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" "${POSTGRES_DB}_v2_test"'
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" agent_observability_v2_lab'
backend/.venv/Scripts/python.exe scripts/test_backend.py --ignore=tests/backend_v2
```

`backend/tests/backend_v2` 要求专用库名以 `_v2_test` 结尾。下例使用根目录 `.env` 派生连接串并在进程环境内传入 pytest。`agent_observability_v2_lab` 是这些测试使用的隔离实验库。用本地 Compose 的初始化用户执行，测试夹具需要建表、建角色和设置权限。

```powershell
cd backend
$env:TEST_DATABASE_URL = & .venv/Scripts/python.exe -c 'from sqlalchemy import make_url; from app.core.config import database_url; url = make_url(database_url()); print(url.set(database=url.database + "_v2_test").render_as_string(hide_password=False))'
.venv/Scripts/python.exe -m pytest -q tests/backend_v2
Remove-Item Env:TEST_DATABASE_URL
.venv/Scripts/python.exe -m ruff check . ../scripts
```

在 `frontend` 目录执行：

```text
npm test
npm run build
npx playwright install chromium
npm run test:e2e:v2:mock
```

`npm run build` 包含 `vue-tsc --noEmit`。浏览器测试使用 API 夹具。建议另在运行中的完整应用核对实测批次、Q24 错误定位和数据库证据页面。

## 故障排查与停止

| 现象 | 操作 |
| --- | --- |
| PostgreSQL 端口占用 | 在 `.env` 修改 `POSTGRES_PORT`，重新启动 Compose 服务。已有容器使用旧密码时，请保持其初始化时的数据库账户配置。 |
| API 端口占用或网页请求失败 | 修改 `.env` 的 `API_PORT` 与 `frontend/.env.local` 的前端 API 地址。前端使用非 5173 端口时同步调整 `CORS_ORIGINS` 并重启服务。 |
| `/health` 正常但 `/api/v4/regression` 返回 404 | 检查相应端口运行的是本次交付的后端代码。 |
| 批次一直排队 | 检查执行 Worker 是否还在运行，以及 API、Worker 和导入脚本是否连接同一个库。 |

使用 `Ctrl+C` 停止应用进程，在仓库根目录执行 `docker compose stop db` 停止数据库。PostgreSQL 的数据保存在 Compose 卷中。
