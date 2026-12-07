# 桌面观测台产品质量改进

范围：现有 Vue 3 / TypeScript 前端。复用现有 Canvas、SVG、CSS 和原生 Vue 控件；当前分支未安装 Element Plus 或 ECharts。保留既有路由、API、PostgreSQL 表结构、应用场景和数据口径。

## 现状与影响排序

| 优先级 | 问题 | 实施方案 |
| --- | --- | --- |
| P0 | Trace 首屏将状态、三种耗时、水位混排；最终成功会掩盖失败过的尝试；固定详情覆盖拓扑 | 紧凑运行摘要、异常直达、桌面并列检查器；在拓扑、树、瀑布与事件之间保留选择 |
| P1 | 总览有统计和趋势，但缺少容易解释的运行状态构成，图表读数依赖悬停 | 展示排队、运行与终态计数；提供明确坐标刻度和可读数据；保留数据范围与聚合水位 |
| P1 | 已有实验结果被配置表单推到下方；计划树对算子、行数、索引和缓冲区的区分较弱 | 已选结果优先；同尺度对比 P50/P95；突出正确性、实测指标及计划树，保留 JSON 与导出 |
| P2 | 两种资源管理页面表格与详情入口不够一致，打开详情后容易找不到操作区 | 对齐列表和筛选；让详情标题可聚焦，保留 API 分页和写入反馈 |
| P2 | 窄窗口顶部导航、宽表与固定侧页容易互相挤占 | 1366/1280/1024 桌面优先；窄窗口自动换行，宽图和宽表各自在容器内滚动 |

## 统一设计方案

- 深色底 `#111923`、前景 `#e6edf3`、主面板 `#18232f`、分隔 `#344455`、交互蓝 `#9ec7ff`；错误、运行、成功和关键路径分别使用莓红、蓝、青绿、琥珀，状态始终附文字。提供投影用浅色主题。
- Segoe UI 与系统中文字体；页面标题 30 px、小节 16–18 px、正文 14 px、辅助信息 12–13 px。等宽字仅用于标识、序号及 SQL，指标数字保持等宽。
- 间距以 4/8 px 为基准，边框区分任务区域，避免每个指标单独堆卡片。主操作、次操作、链接分别承担提交、改变视图、跳转。
- 诊断布局：`[运行标识与状态] → [排队 / 执行 / 逻辑 / 记录] → [异常线索] → [拓扑、树、瀑布、事件 | 所选 Span 证据]`。缩窄时检查器改为画布下方；拓扑的真实分叉、汇合与异常是视觉重点。
- 使用 CSS 变量统一明暗主题和状态色。用浏览器检查键盘焦点、表格滚动、长标识换行、空状态、错误以及动态通知。按 Trace → 总览 → 数据库 → 资源顺序逐页验证。

## 实现与查看方式

本轮在 `codex/product-ui-quality` 完成，沿用当前集成工作区。产品代码改动集中在 `frontend`，没有修改数据库迁移、服务端或 API 契约，也没有新增依赖。

| 页面 | 交付内容 | 主要代码 |
| --- | --- | --- |
| 桌面框架 | 深色默认、浅色切换并记忆、颜色与互动变量、键盘跳到主要内容、窄窗口导航换行 | `App.vue`、`design-system.css` |
| Trace | 拖动独立节点后重画连线，支持 Shift + 方向键、缩放、还原与自适应；独立呈现排队、执行与逻辑时间；从失败尝试直达 Span，并提供仅错误事件筛选；瀑布图同时呈现归属层级与耗时 | `v2/TraceV2Page.vue`、`v2/GraphView.vue`、`v2/Waterfall.vue` |
| 总览 | 有纵轴和可读数值表的趋势；状态构成中从进行中总数扣除已排队项；保持时钟、查询范围与聚合水位语义 | `v2/OverviewV2Page.vue` |
| 数据库 | 已选实验先展示结果，配置可展开；同尺度 P50/P95；可从不同方案选取样本并排看计划；行数、循环、算子耗时与共享块命中/读入分别呈现；回归查询报告保留三档实测与写入、空间和正确性口径 | `v2/ExperimentsPage.vue`、`v2/PlanTree.vue`、`regression/RegressionPage.vue` |
| 资源 | Agent 状态由现有 API 筛选，两页均提供明确标注的当前页搜索；查看和关闭时移交焦点；保留分页、现有创建/编辑/启停与运行历史 | `pages/AgentsPage.vue`、`pages/TasksPage.vue` |

课堂演示可打开 [Trace（已完成、曾重试）](http://127.0.0.1:5178/#/analysis?run=1dfc5d93-9e42-401f-9959-63fac9c57e70)，拖开重试节点、点击「定位首次失败」、切换至时间瀑布，再打开[数据库证据](http://127.0.0.1:5178/#/regression?batch=f3ad206a-4d7c-44cb-b75e-cef06a9eff70&view=experiment)。默认并列展示图和 Span，投影可切换浅色。节点移动只存在于当前图视图内，切换视图或刷新后回到自动布局。

## 截图对比

| 页面 | 改前 | 改后 |
| --- | --- | --- |
| 拓扑与 Span | [拓扑](../reports/ui-quality/before/trace.png) | [拓扑](../reports/ui-quality/after/trace.png) · [拖动节点](../reports/ui-quality/after/trace-node-drag.png) · [Span 检查器](../reports/ui-quality/after/trace-inspector.png) |
| 时间瀑布 | [瀑布](../reports/ui-quality/before/waterfall.png) | [调用树与瀑布](../reports/ui-quality/after/waterfall.png) · [错误事件](../reports/ui-quality/after/trace-errors.png) |
| 运行总览 | [总览](../reports/ui-quality/before/overview.png) | [总览](../reports/ui-quality/after/overview.png) |
| PostgreSQL 证据 | [回归查询](../reports/ui-quality/before/db-evidence.png) | [回归查询](../reports/ui-quality/after/db-evidence.png) |
| V2 实验 | [实验工作区](../reports/ui-quality/before/experiments.png) | [实验工作区](../reports/ui-quality/after/experiments.png) · [并排计划（契约夹具）](../reports/ui-quality/contracts/experiment-plan-contract.png) |
| 资源管理 | [Agent](../reports/ui-quality/before/agents.png) · [任务](../reports/ui-quality/before/tasks.png) | [Agent](../reports/ui-quality/after/agents.png) · [任务](../reports/ui-quality/after/tasks.png) |
| 笔记本与投影 | — | [1280 深色](../reports/ui-quality/after/trace-1280.png) · [1280 浅色](../reports/ui-quality/after/trace-light-1280.png) |

Trace 同一 Run 对照。总览截图的取样时间不同，演示批次在截图期间完成，数值变化不属于 UI 对照结果。改前的数据库证据截图取自仓库留存截图，读取同一份 PostgreSQL 报告。契约夹具计划截图专门用于展示布局；其他截图来自本地实际服务，轨迹输入使用仓库既有受控模拟场景。

## 验证与遗留问题

- `npm run build`（含 `vue-tsc --noEmit`）、`npm test`（8 项）与 `npm run test:e2e:v2:mock`（8 项）。覆盖 SSE 续传、回放、50 节点/500 Span、节点拖移且连线跟随、键盘移位、六类实验参数、并排计划、导出与主题记忆。
- 实机用本地 PostgreSQL、API 和 Worker 运行 24 组配对，两版各 24 次成功，执行 P95 为 602.9 → 1,064.4 ms。浏览器核验主题记忆、节点拖动与复位、错误直达、交互筛选、读取实测报告。13 个页面与视图在 1440 / 1366 / 1280 / 1024 px 均无页面横向溢出；验证过程中无 JavaScript 页面异常。
- 初次 UI 验收时 V2 数据集加载未开放；后续已补齐隔离库加载和校验。当前操作与验证见 [标准数据集加载手册](25-benchmark-dataset-loader.md)。

### Web Interface Guidelines 审查

使用 Vercel `web-design-guidelines` 随技能固定的规则快照，审查本轮涉及的控制台、轨迹、总览、数据库和资源模块。已修复新入口的标签、键盘等价操作、焦点回归、主题根节点、滚动区命名、可读数字和非颜色状态提示。其余范围内发现：

- `frontend/src/v2/OverviewV2Page.vue:16`：总览时间窗口尚不能通过 URL 分享。
- `frontend/src/v2/TraceV2Page.vue:33`：Span 已可深链；回放位置、事件筛选和临时节点位置尚不写入 URL。
- `frontend/src/v2/GraphView.vue:190`：节点使用原生按钮，无额外虚拟化；50 节点 / 500 Span 浏览器回归通过。瀑布行采用 `content-visibility`。
- `frontend/src/pages/AgentsPage.vue:93`、`frontend/src/pages/TasksPage.vue:31`：旧表单没有跨页面的未保存草稿提示；当前页搜索范围不跨页。
