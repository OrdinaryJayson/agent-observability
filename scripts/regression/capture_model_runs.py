"""Capture a bounded, paired Qwen workload. Run explicitly from an authorized machine."""

import argparse
import concurrent.futures
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

MODEL = "Qwen/Qwen3-4B-AWQ"
SCHEMA = 1

# Original, short teaching notes about public PostgreSQL concepts.
TOPICS = (
    ("执行计划", "EXPLAIN 展示优化器选择的执行计划及估算值。EXPLAIN ANALYZE 实际执行语句并报告实际耗时和行数。", "BUFFERS 展示共享缓冲区命中和读取等统计。比较索引前后时应核对结果一致，并区分执行时间和客户端时间。"),
    ("GIN 索引", "GIN 适合一个值含多个可检索元素的数据，例如 JSONB。JSONB GIN 的操作符类决定可支持的操作及索引项。", "索引会增加存储、建索引和写入维护成本。评估 GIN 时可以同时记录查询计划、缓冲区统计和索引大小。"),
    ("事务隔离", "READ COMMITTED 下，普通 SELECT 读取语句开始时可见的已提交行。单个事务中两个不同语句可能看到不同快照。", "REPEATABLE READ 使用稳定快照。应用程序遇到序列化失败时应在事务边界重试，不能只重试最后一句。"),
    ("游标分页", "OFFSET 分页在深页仍要处理被跳过的记录。可用排序字段和唯一键组合来获得稳定次序。", "键集分页从已知排序键继续扫描。查询条件与索引排序应匹配，还要明确数据变动时的快照语义。"),
    ("物化聚合", "物化视图存储查询结果，查询时可直接访问。基础数据变更后，之前物化的结果可能变旧。", "评估聚合应同时衡量查询耗时、刷新时间和额外空间。比较不同路径应采用一致的过滤条件和数据版本。"),
    ("写入幂等", "唯一约束能防止相同业务键写入两次。客户端遇到请求超时，应把未知结果与已知失败区分开。", "日志、终态和派生摘要在同一事务提交，可以避免半完成状态。重复请求需要复用原幂等键并核对请求内容。"),
    ("B 树索引", "B 树能支持常见等值与范围查询。复合索引字段顺序影响能有效缩小扫描范围的查询。", "优化器可能根据选择率、排序和成本选择顺序扫描。需要用实际计划验证索引是否适合当前负载。"),
    ("事件回放", "按运行及序号保存事件，便于定位同一轨迹的状态变化。重复交付的消息可按生产者事件标识去重。", "校验投影时可以从原始事件重建摘要。重建与在线写入使用同一指标口径，便于比较两种路径的结果。"),
)
ANGLES = ("保留可观察字段", "保留使用前提", "保留权衡和操作步骤")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def request_call(url, key, node, prompt, limit):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {
        "model": MODEL,
        "stream": False,
        "max_tokens": limit,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": prompt + "\n/no_think"}],
    }
    request = Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    call = {
        "node": node, "start": now(), "end": None, "elapsed_ms": None,
        "http_status": None, "response_id": None, "model": None,
        "finish_reason": None, "input_tokens": None, "output_tokens": None,
        "error": None,
    }
    output = ""
    started = time.perf_counter_ns()
    try:
        with urlopen(request, timeout=25) as response:
            call["http_status"] = response.status
            raw = response.read(256 * 1024)
        data = json.loads(raw)
        choice = data["choices"][0]
        output = (choice["message"].get("content") or "").rsplit("</think>", 1)[-1].split("<think>", 1)[0].strip()
        call["response_id"] = data.get("id")
        call["model"] = data.get("model")
        call["finish_reason"] = choice.get("finish_reason")
        usage = data.get("usage") or {}
        for target, source in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
            value = usage.get(source)
            if type(value) is int and value >= 0:
                call[target] = value
        if call["model"] != MODEL:
            call["error"] = "UnexpectedModel"
        elif not output:
            call["error"] = "EmptyResponse"
    except HTTPError as exc:
        call["http_status"] = exc.code
        call["error"] = f"HTTP{exc.code}"
        exc.close()
    except (URLError, OSError):
        call["error"] = "TransportError"
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        call["error"] = "InvalidResponse"
    finally:
        call["elapsed_ms"] = round((time.perf_counter_ns() - started) / 1_000_000, 3)
        call["end"] = now()
    return call, output


def capture(pool, url, key, pair, side):
    topic, first, second = TOPICS[(pair - 1) % len(TOPICS)]
    angle = ANGLES[(pair - 1) // len(TOPICS)]
    started_at = now()
    prep = f"主题：{topic}。请仅根据下列材料用一句中文提炼要点，{angle}。"
    jobs = [pool.submit(request_call, url, key, node, f"{prep}\n材料：{passage}", 104)
            for node, passage in (("read_a", first), ("read_b", second))]
    results = [job.result() for job in jobs]
    calls = [result[0] for result in results]
    if all(call["error"] is None for call in calls):
        instruction = ("核对两条摘要是否忠于原文，并给出一句结论。" if side == "baseline" else
                       "逐条核对两条摘要的关键事实，给出依据、适用边界和最终结论，分三行输出。")
        review = f"{instruction}\n原文：{first}\n{second}\n摘要 A：{results[0][1][:700]}\n摘要 B：{results[1][1][:700]}"
        call, _ = request_call(url, key, "review", review, 96 if side == "baseline" else 160)
        calls.append(call)
    return {"id": uuid4().hex, "pair": pair, "side": side, "topic": topic,
            "start": started_at, "end": now(), "calls": calls}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=24, choices=range(1, 25), metavar="1..24")
    args = parser.parse_args()
    url = os.environ.get("AGENT_CAPTURE_URL", "").strip()
    parsed_url = urlparse(url)
    if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username or parsed_url.password or parsed_url.query or parsed_url.fragment or not parsed_url.path.endswith("/chat/completions"):
        parser.error("Set AGENT_CAPTURE_URL to the HTTPS chat completions endpoint")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    existing = [json.loads(line) for line in args.output.read_text(encoding="utf-8").splitlines()] if args.output.exists() else []
    header = existing[0] if existing else {"schema": SCHEMA, "capture_id": str(uuid4()), "model": MODEL, "pairs": args.pairs, "created_at": now()}
    if header["schema"] != SCHEMA or header["model"] != MODEL or header["pairs"] != args.pairs:
        parser.error("Existing capture uses a different schema, model or pair count")
    completed = {(item["pair"], item["side"]) for item in existing[1:]}
    if len(completed) != len(existing[1:]):
        parser.error("Existing capture contains duplicate run identities")
    key = os.getenv("AGENT_CAPTURE_KEY")
    with args.output.open("a", encoding="utf-8") as out, concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        if not existing:
            out.write(json.dumps(header, ensure_ascii=False) + "\n")
            out.flush()
        failures = 0
        for pair in range(1, args.pairs + 1):
            sides = ("baseline", "candidate") if pair % 2 else ("candidate", "baseline")
            for side in sides:
                if (pair, side) in completed:
                    continue
                record = capture(pool, url, key, pair, side)
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()
                calls = record["calls"]
                ok = len(calls) == 3 and all(call["error"] is None for call in calls)
                print(f"{pair}/{args.pairs} {side}: {'OK' if ok else 'ERROR'}, {len(calls)} requests", flush=True)
                failures = 0 if ok else failures + 1
                if any(call["http_status"] in (401, 403, 404) for call in calls) or failures >= 3:
                    raise SystemExit("Capture stopped after service errors. Partial measurements were saved.")
                time.sleep(0.2)


if __name__ == "__main__":
    main()
