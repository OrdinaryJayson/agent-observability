# v3 交付与现场运行

在「版本变更与影响」工作台中，固定 12 条奖学金用例按真实读取的规则版本核算。项目保存用例、批次、输入版本、轨迹和核算金额，运行状态与质量判定分开显示。只重跑实际引用误录版本的用例，并通过原 Run ID 保留重跑关系。整个场景不依赖模型服务。

## 本机启动

先按 [部署指南](26-deployment.md) 安装依赖并配置根目录 `.env`，启动 PostgreSQL。以下演示使用独立的 `agent_observability_v3_showcase` 库，不修改已有 v1/v2 数据。

从仓库根目录创建库（仅首次）：

```powershell
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" agent_observability_v3_showcase'
```

在两个终端分别进入 `backend`，执行相同的连接配置。连接串在进程环境内使用，不需要输出到终端：

```powershell
$env:DATABASE_URL = & .venv/Scripts/python.exe -c 'from sqlalchemy import make_url; from app.core.config import database_url; print(make_url(database_url()).set(database="agent_observability_v3_showcase").render_as_string(hide_password=False))'
```

终端一启动 API：

```powershell
.venv/Scripts/python.exe -m app.migrate
$env:API_PORT = '8103'
$env:CORS_ORIGINS = 'http://127.0.0.1:5177'
.venv/Scripts/python.exe -m app
```

终端二启动 Worker，可另开一个终端用不同 ID 启动第二个：

```powershell
.venv/Scripts/python.exe -m app.worker --worker-id defense-a
```

终端三进入 `frontend`：

```powershell
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8103/api/v1'
$env:VITE_V2_API_BASE_URL = 'http://127.0.0.1:8103/api/v2'
$env:VITE_V3_API_BASE_URL = 'http://127.0.0.1:8103/api/v3'
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5177 --strictPort
```

打开[工作台](http://127.0.0.1:5177/#/impact)，点击「准备演示数据」。也可以在仓库根目录提前执行以下命令，生成并核查三批结果：

```powershell
backend/.venv/Scripts/python.exe scripts/v3/prepare_demo.py --api-url http://127.0.0.1:8103
```

若计划现场提交定向重跑，在空演示库准备时加 `--before-rerun`。该选项不删除既有修正批次。更换演示库会改变运行 ID；第一段演示直接从工作台点 **S01 的误录运行轨迹**，无需记 ID。[PPT 初稿](../reports/v3/v3-defense-first-draft.pptx)主体 5 页，带计时与切换提示；两张备用页含实际运行截图。[答辩时序](21-v3-product-expansion.md)以约 10 分钟计。

## 验收证据

| 检查 | 实际结果 |
|---|---|
| 基线与误录 | 基线 12/12 通过。误录批次 12/12 运行成功，其中 4 条质量不符。 |
| 影响查询 | PostgreSQL 返回 S01、S04、S07、S10，与独立预置集合一致。 |
| 定向重跑 | 4/4 修正通过，其余 8 条未重跑；原运行、旧金额及旧版本可查。 |
| 浏览器与后端 | 实际浏览器核查范围、重跑结果、轨迹和手机页面。67 项重点后端回归通过，覆盖新旧数据库迁移、限权角色、v2 引擎和 v3 重跑链路；前端 8 项测试及生产构建通过。 |
| JSONB 索引实验 | 100,000 Span、1% 选择率，每案 3 次预热和 15 次正式测量。无候选 GIN 与 `jsonb_path_ops` 返回相同的 1,000 行。客户端中位数 51.96 → 28.90 ms，独立 EXPLAIN 执行中位数 22.22 → 1.70 ms，候选索引 496 KiB。另测了 `jsonb_ops` 并保存在原始导出中。 |

[业务验收记录](../reports/v3/impact-evidence.json)和 [GIN 原始导出](../reports/v3/gin-100k-raw.json)包含原始样本、执行计划和结果校验。GIN 使用 B 模块的隔离合成夹具，结论只针对本次日志属性查询，不代表 v3 影响查询的加速。可按 [B 交付记录的环境说明](deliveries/B-v2.md#安装和启动交接)准备专用测试库，设置 `B_V2_EVIDENCE_SPANS=100000` 和 `B_V2_EVIDENCE_DIR` 后，仅运行 `pytest tests/backend_v2/test_lab.py -k "query_experiments and JSONB_GIN"`。

## 代码入口与范围

- [数据库迁移](../database/migrations/008_impact_workbench.sql)：不可变版本、引用一致性、影响查询索引。
- [工作台 API](../backend/app/api/v3_impact.py)与[服务](../backend/app/services/v3_impact.py)：批次准备、版本查询和幂等重跑。
- [核算与落库](../backend/app/services/v3_impact_runtime.py)：工作流节点读取实际规则；终态同事务核对并记录计算结果。
- [前端页面](../frontend/src/v3/ImpactPage.vue)和[端到端数据库测试](../backend/tests/backend_v2/test_impact_workbench.py)。

本次交付限定为固定课程案例与直接版本引用查询。通用资产管理、多层血缘、全量实验导入和实验室模型调用未列入本次答辩版。
