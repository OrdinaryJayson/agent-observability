"""Prepare and verify the course demo through the same API used by the UI."""

import argparse
import json
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx

EXPECTED_IMPACT = ["S01", "S04", "S07", "S10"]


def prepare(client, *, baseline_only=False, seconds=150):
    def request(method, path="", **kwargs):
        response = client.request(method, "/api/v3/impact" + path, **kwargs)
        response.raise_for_status()
        return response.json()["data"]

    def settled(*phases):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            result = {b["phase"]: b for b in request("GET")["batches"]}
            if all(p in result and not result[p]["counts"]["pending"] for p in phases):
                for phase in phases:
                    if result[phase]["counts"]["ungraded"]:
                        raise RuntimeError(
                            f"{phase} contains ungraded runs; check Worker logs"
                        )
                return result
            sleep(0.75)
        raise TimeoutError("Runs are not finished. Verify that a Worker is running.")

    request("POST", "/setup")
    initial = settled("BASELINE", "INCORRECT")
    base, bad = initial["BASELINE"], initial["INCORRECT"]
    path = f"/batches/{bad['batch_id']}"
    affected = request("GET", path + "/affected")
    ids = [item["case_id"] for item in affected["items"]]
    failed = [item["case_id"] for item in bad["items"] if item["passed"] is False]
    if base["counts"]["passed"] != 12 or ids != EXPECTED_IMPACT or failed != ids:
        raise RuntimeError(
            "Baseline or affected cases did not match the independent fixture"
        )

    result = {
        "case_count": base["counts"]["total"],
        "baseline_passed": base["counts"]["passed"],
        "incorrect_execution_success": sum(
            x["run_status"] == "SUCCESS" for x in bad["items"]
        ),
        "incorrect_passed": bad["counts"]["passed"],
        "affected_cases": ids,
        "affected_count": len(ids),
        "unaffected_count": base["counts"]["total"] - len(ids),
        "trace_run_id": bad["items"][0]["run_id"],
        "trace_span_id": bad["items"][0]["span_id"],
    }
    if not baseline_only:
        replay = request(
            "POST",
            path + "/rerun",
            headers={"Idempotency-Key": "v3-demo-" + uuid4().hex},
            json={"case_ids": ids},
        )
        completed = settled("INCORRECT", "CORRECTED")
        corrected = completed["CORRECTED"]
        originals = {x["case_id"]: x for x in bad["items"]}
        if (
            corrected["batch_id"] != replay["batch_id"]
            or corrected["counts"]["passed"] != len(ids)
            or [x["case_id"] for x in corrected["items"]] != ids
            or completed["INCORRECT"] != bad
            or any(
                x["retry_of_run_id"] != originals[x["case_id"]]["run_id"]
                for x in corrected["items"]
            )
        ):
            raise RuntimeError(
                "Correction or preserved history did not match the expected outcome"
            )
        result.update(
            corrected_total=corrected["counts"]["total"],
            corrected_passed=corrected["counts"]["passed"],
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--before-rerun",
        action="store_true",
        help="Leave the correction for a live demo",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with httpx.Client(base_url=args.api_url, trust_env=False, timeout=20) as client:
        result = prepare(client, baseline_only=args.before_rerun)
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    main()
