"""Workflow definitions for the Agent Observability course demonstration."""

from copy import deepcopy
from dataclasses import dataclass


ROLES = {
    "planner": "规划 Agent",
    "retriever": "知识库检索 Agent",
    "browser": "外部检索 Agent",
    "analyst": "资料分析 Agent",
    "writer": "报告撰写 Agent",
    "reviewer": "引证复核 Agent",
}


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    comparison: str
    baseline: dict
    candidate_changes: dict
    seeds: range

    def candidate(self):
        definition = deepcopy(self.baseline)
        for node in definition["nodes"]:
            node["config"].update(self.candidate_changes.get(node["node_key"], {}))
        return definition


def control(key, name, kind, **config):
    return {
        "node_key": key,
        "name": name,
        "type": kind,
        "role_key": None,
        "config": config,
    }


def operation(key, name, kind, role, duration, *, failure=0, retries=0, tokens=None):
    node = control(
        key,
        name,
        kind,
        duration_ms=duration,
        failure_probability=failure,
        max_retries=retries,
    )
    node["role_key"] = role
    if tokens is not None:
        node["config"].update(input_tokens=tokens[0], output_tokens=tokens[1])
    return node


def edge(source, target, route="ALWAYS"):
    return {"source": source, "target": target, "route": route}


def chain(*keys):
    return [edge(a, b) for a, b in zip(keys, keys[1:])]


def workflow(scenario, nodes, edges):
    roles = {node["role_key"] for node in nodes}
    return {
        "schema_version": "2.0",
        "scenario": scenario,
        "roles": [
            {"role_key": key, "name": label}
            for key, label in ROLES.items()
            if key in roles
        ],
        "nodes": [
            control("start", "开始", "START"),
            *nodes,
            control("end", "结束", "END"),
        ],
        "edges": edges,
    }


def scenarios():
    # Consecutive seeds in paired batches. The fixed outcome samples for the UI are separate.
    return {
        "literature": Scenario(
            name="多 Agent 文献综述",
            description="规划、检索、提取证据、撰写、引证复核依次执行。V2 缩短综合步骤并减少模拟上下文 Token。",
            comparison="文献综述 · 综合耗时优化",
            baseline=workflow(
                "RESEARCH_PIPELINE",
                [
                    operation(
                        "plan", "制定检索计划", "LLM", "planner", 120, tokens=(480, 109)
                    ),
                    operation("search", "检索候选论文", "RETRIEVAL", "retriever", 180),
                    operation("extract", "提取证据与来源", "TOOL", "analyst", 140),
                    operation(
                        "synthesize",
                        "综合证据并起草",
                        "LLM",
                        "writer",
                        560,
                        tokens=(5860, 895),
                    ),
                    operation(
                        "review", "复核引文", "LLM", "reviewer", 130, tokens=(1300, 180)
                    ),
                ],
                chain(
                    "start", "plan", "search", "extract", "synthesize", "review", "end"
                ),
            ),
            candidate_changes={
                "synthesize": {
                    "duration_ms": 245,
                    "input_tokens": 3160,
                    "output_tokens": 780,
                }
            },
            seeds=range(1001, 1025),
        ),
        "knowledge": Scenario(
            name="知识库问答与回退",
            description="本地召回后按种子选择直接答复或外部回退，汇合后给出带引用的答复。V2 缩短回退检索。",
            comparison="知识库问答 · 回退链路对照",
            baseline=workflow(
                "QUALITY_GATE",
                [
                    operation(
                        "local_lookup", "查询知识库", "RETRIEVAL", "retriever", 135
                    ),
                    control("route", "是否需要扩展检索", "CONDITION", result="SEEDED"),
                    operation(
                        "local_context", "整理本地上下文", "TOOL", "analyst", 105
                    ),
                    operation(
                        "external_lookup", "回退至外部检索", "RETRIEVAL", "browser", 550
                    ),
                    operation("rank", "重排外部来源", "TOOL", "analyst", 145),
                    control("context", "汇合证据", "MERGE"),
                    operation(
                        "answer",
                        "生成带引用的答复",
                        "LLM",
                        "writer",
                        210,
                        tokens=(2050, 405),
                    ),
                ],
                [
                    *chain("start", "local_lookup", "route"),
                    edge("route", "local_context", "PASS"),
                    edge("route", "external_lookup", "FAIL"),
                    *chain("local_context", "context"),
                    *chain("external_lookup", "rank", "context", "answer", "end"),
                ],
            ),
            candidate_changes={"external_lookup": {"duration_ms": 290}},
            seeds=range(2001, 2025),
        ),
        "report": Scenario(
            name="多源资料报告",
            description="三路采集和提取后汇合，再撰写报告和复核。V2 为外部资料采集增加一次重试。",
            comparison="多源报告 · 重试策略对照",
            baseline=workflow(
                "RESEARCH_PIPELINE",
                [
                    operation(
                        "outline",
                        "拆解研究问题",
                        "LLM",
                        "planner",
                        180,
                        tokens=(690, 188),
                    ),
                    operation(
                        "fetch_docs", "召回本地文档", "RETRIEVAL", "retriever", 155
                    ),
                    operation(
                        "fetch_specs",
                        "检索外部规范",
                        "RETRIEVAL",
                        "browser",
                        400,
                        failure=0.14,
                    ),
                    operation(
                        "fetch_records", "读取结构化记录", "TOOL", "analyst", 160
                    ),
                    operation(
                        "read_docs",
                        "提炼文档证据",
                        "LLM",
                        "analyst",
                        225,
                        tokens=(2280, 470),
                    ),
                    operation("read_specs", "提取规范要点", "TOOL", "analyst", 125),
                    operation(
                        "profile_records", "汇总记录摘要", "TOOL", "analyst", 165
                    ),
                    control("merge", "整合三路证据", "MERGE"),
                    operation(
                        "compare",
                        "归纳差异与冲突",
                        "LLM",
                        "analyst",
                        190,
                        tokens=(2750, 408),
                    ),
                    operation(
                        "compose", "撰写报告", "LLM", "writer", 330, tokens=(4900, 1300)
                    ),
                    operation(
                        "review",
                        "校对报告和出处",
                        "LLM",
                        "reviewer",
                        200,
                        tokens=(2800, 340),
                    ),
                ],
                [
                    *chain("start", "outline", "fetch_docs", "read_docs", "merge"),
                    *chain("outline", "fetch_specs", "read_specs", "merge"),
                    *chain("outline", "fetch_records", "profile_records", "merge"),
                    *chain("merge", "compare", "compose", "review", "end"),
                ],
            ),
            candidate_changes={"fetch_specs": {"max_retries": 1}},
            seeds=range(3001, 3029),
        ),
        "search": Scenario(
            name="跨源并行检索",
            description="本地与外部检索并行，汇合后生成摘要。V2 的外部检索耗时增加，部分运行会重试或失败。",
            comparison="跨源检索 · 外部检索回归",
            baseline=workflow(
                "PARALLEL_RETRIEVAL",
                [
                    operation(
                        "plan",
                        "拆分检索子查询",
                        "LLM",
                        "planner",
                        125,
                        tokens=(390, 96),
                    ),
                    operation(
                        "local_lookup", "本地向量检索", "RETRIEVAL", "retriever", 230
                    ),
                    operation(
                        "remote_lookup",
                        "外部资料检索",
                        "RETRIEVAL",
                        "browser",
                        260,
                        retries=1,
                    ),
                    control("merge", "合并检索结果", "MERGE"),
                    operation(
                        "answer",
                        "汇总检索证据",
                        "LLM",
                        "writer",
                        165,
                        tokens=(1730, 336),
                    ),
                ],
                [
                    *chain("start", "plan", "local_lookup", "merge", "answer", "end"),
                    *chain("plan", "remote_lookup", "merge"),
                ],
            ),
            candidate_changes={
                "remote_lookup": {"duration_ms": 560, "failure_probability": 0.28}
            },
            seeds=range(4001, 4029),
        ),
    }
