# 部署和启动

本指南从干净的检出开始，在同一台电脑运行 PostgreSQL、FastAPI、执行 Worker 和 Vue 工作台。答辩使用仓库附带的采集记录，可以离线恢复数据。

## 1. 安装与配置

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

## 2. 迁移及启动应用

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

## 3. 恢复课堂数据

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
- 在 **回归诊断 → 数据库证据** 查看本机可直接读取的已存实验报告。要重跑聚合、SQL 改写或读一致性对照，按 [实验方法](23-agent-regression.md) 创建隔离库。要使用 10 万或 100 万 Span 的索引实验，按 [BENCH 数据集手册](25-benchmark-dataset-loader.md) 启动额外的实验 Worker。

只需体验基本流程时，也可以从空库打开「回归诊断」并等待 Worker 完成自动提交的受控批次。在课程演示库运行 `backend/.venv/Scripts/python.exe scripts/v2/seed_course_demo.py` 可加载串并行工作流、重试和取消等额外场景。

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
| 本地端口与答辩文件不同 | PPT 外链使用默认端口 5173。用实际地址打开「回归诊断」和「运行中心」，或使用 PPT 内的两张离线截图。 |

使用 `Ctrl+C` 停止应用进程，在仓库根目录执行 `docker compose stop db` 停止数据库。PostgreSQL 的数据保存在 Compose 卷中。
