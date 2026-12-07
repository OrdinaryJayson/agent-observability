# 答辩材料与实验记录

| 文件 | 用途 |
| --- | --- |
| [最终答辩 PPT](regression/Agent执行轨迹观测与回归诊断.pptx) | 暨大背景版，9 页主讲含 7 分 30 秒和两段实机，5 页隐藏附录可通过按钮调出。使用 PowerPoint 放映，讲稿在每页备注。 |
| [提问答辩手册](regression/Agent轨迹观测项目-提问答辩手册-交付版.docx) · [PDF](regression/Agent轨迹观测项目-提问答辩手册-交付版.pdf) | 2–3 分钟答疑准备，以及设计、事务、索引、数据来源和小组工作记录的追问。 |
| [主讲页预览](regression/preview/main-pages.png) · [附录预览](regression/preview/appendices.png) | 快速浏览 14 页版式。 |
| [离线采集记录及口径](regression/data/README.md) | 恢复两段现场演示所需的模型实测和故障注入案例。 |
| [读一致性](regression/read-snapshot.json) · [查询收益与写入代价](regression/benchmark.json) · [SQL 执行计划](regression/query-plan.json) | PostgreSQL 实验记录，与 [实验方法](../docs/23-agent-regression.md) 对照。 |
| [界面改进](ui-quality/) · [标准数据集](dataset-loader/) · [扩展场景](v3/) · [v2 验收](v2/) | 界面对照截图、实验导出及阶段验收。其他 PPT 为历次迭代稿。 |

从 [部署和启动指南](../docs/26-deployment.md#3-恢复课堂数据) 恢复答辩数据。在第 3 页打开失败运行列表后，选择「提炼材料 B 调用超时」的 Q24。第 6 页打开回归诊断后，进入最新的实测批次，选中 `review` 并定位 Q18。运行和批次在新库导入时分配本机 ID。没有启动服务时，使用 PPT 内置的备用截图 A、B。
