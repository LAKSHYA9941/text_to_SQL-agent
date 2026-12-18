"""Execution-accuracy evaluation over evals/questions.jsonl.

Usage (from backend/):
    python evals/run_evals.py --version v2
    python evals/run_evals.py --version v2 --refresh
    python evals/run_evals.py --gold-only        # check gold SQL without an LLM key
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import date, datetime
from datetime import time as dt_time
from decimal import Decimal
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

EVALS_DIR = Path(__file__).resolve().parent


def normalize_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, Decimal):
        return round(float(value), 2)
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, int):
        return value
    if isinstance(value, (date, datetime, dt_time)):
        return value.isoformat()
    return str(value)


def normalize_rows(rows: list[list[Any]]) -> list[tuple]:
    return [tuple(normalize_value(v) for v in row) for row in rows]


def rows_equal(gold: list[tuple], pred: list[tuple], order_matters: bool) -> bool:
    if len(gold) != len(pred):
        return False
    if order_matters:
        return gold == pred
    return Counter(gold) == Counter(pred)


def load_questions(path: Path) -> list[dict[str, Any]]:
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def gold_only(questions: list[dict[str, Any]]) -> int:
    from app.config import get_settings
    from app.db import ensure_meta_tables
    from app.schema_ctx import build_demo_ctx
    from app.sql_guard import validate_sql

    settings = get_settings()
    try:
        ensure_meta_tables()
    except Exception as exc:
        print(f"WARNING: meta tables not ready: {exc}")
    ctx = build_demo_ctx(force=True)
    assert settings is not None
    failures = 0
    for item in questions:
        sql = item.get("gold_sql") or ""
        if not sql:
            continue
        try:
            validated = validate_sql(sql, ctx)
            ctx.max_rows = 1000
            from app.db import execute_sql

            columns, rows, count = execute_sql(validated, ctx)
            print(f"OK   {item['id']:>3} rows={count:<4} {item['question'][:70]}")
        except Exception as exc:
            failures += 1
            print(f"FAIL {item['id']:>3} {type(exc).__name__}: {exc}")
    print(f"Gold SQL check: {len([q for q in questions if q.get('gold_sql')]) - failures} passed, {failures} failed")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="v2", choices=["v1", "v2"])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--gold-only", action="store_true")
    parser.add_argument("--questions", default=str(EVALS_DIR / "questions.jsonl"))
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    questions = load_questions(Path(args.questions))
    if args.limit:
        questions = questions[: args.limit]

    if args.gold_only:
        return gold_only(questions)

    import os

    os.environ["EVAL_CACHE_ENABLED"] = "true"
    os.environ["EVAL_REFRESH"] = "true" if args.refresh else "false"
    from app.config import get_settings, reset_settings_cache

    reset_settings_cache()
    settings = get_settings()
    settings.eval_cache_enabled = True
    settings.eval_refresh = args.refresh
    settings.prompt_version = args.version

    from app.db import ensure_meta_tables, execute_sql
    from app.graph import run_agent
    from app.llm import LLMUnavailable
    from app.schema_ctx import build_demo_ctx
    from app.service import build_response

    try:
        ensure_meta_tables()
    except Exception as exc:
        print(f"WARNING: meta tables not ready: {exc}")

    ctx = build_demo_ctx(force=True)
    results: list[dict[str, Any]] = []
    started_all = time.time()

    for item in questions:
        is_unanswerable = item["bucket"] == "unanswerable"
        gold_rows: list[tuple] = []
        gold_error = None
        if item.get("gold_sql"):
            try:
                _, raw_rows, _ = execute_sql(item["gold_sql"], ctx)
                gold_rows = normalize_rows(raw_rows)
            except Exception as exc:
                gold_error = f"{type(exc).__name__}: {exc}"
        started = time.perf_counter()
        try:
            state = run_agent(item["question"], ctx, prompt_version=args.version)
            response = build_response(state, args.version)
        except LLMUnavailable as exc:
            print(f"ERROR: {exc}")
            print("Set GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY, or run with --gold-only.")
            return 2
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        abstained = bool(state.get("abstained"))
        if is_unanswerable:
            score = 1.0 if abstained else 0.0
            valid_sql = 1 if abstained else 0
            predicted_rows: list[tuple] = []
        else:
            executed = bool(state.get("executed")) and not state.get("error")
            valid_sql = 1 if (executed and response["sql"]) else 0
            predicted_rows = normalize_rows(response["rows"]) if executed else []
            if gold_error or not executed:
                score = 0.0
            else:
                score = 1.0 if rows_equal(gold_rows, predicted_rows, bool(item.get("order_matters"))) else 0.0
        results.append(
            {
                "id": item["id"],
                "bucket": item["bucket"],
                "question": item["question"],
                "gold_sql": item.get("gold_sql", ""),
                "predicted_sql": response["sql"],
                "score": score,
                "valid_sql": valid_sql,
                "abstained": abstained,
                "attempts": response["attempts"],
                "latency_ms": response["latency_ms"] or elapsed_ms,
                "cost_usd": response["cost_usd_notional"],
                "model_used": response["model_used"],
                "error": gold_error or state.get("error"),
                "gold_rows": len(gold_rows),
                "predicted_rows": len(predicted_rows),
                "explanation": response["explanation"],
            }
        )
        print(
            f"{'PASS' if score else 'FAIL'} {item['id']:>3} [{item['bucket']}] "
            f"attempts={response['attempts']} {response['model_used']}"
        )

    total = len(results)
    if total == 0:
        print("No questions to evaluate.")
        return 1
    correct = sum(r["score"] for r in results)
    summary: dict[str, Any] = {
        "version": args.version,
        "model": settings.configured_providers[0] if settings.configured_providers else "none",
        "total": total,
        "correct": correct,
        "execution_accuracy": round(correct / total, 4),
        "valid_sql_rate": round(sum(r["valid_sql"] for r in results) / total, 4),
        "avg_retries": round(sum(r["attempts"] for r in results) / total, 3),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in results) / total, 1),
        "avg_cost_usd_per_question": round(sum(r["cost_usd"] for r in results) / total, 6),
        "elapsed_seconds": round(time.time() - started_all, 1),
        "prompt_version": args.version,
        "per_bucket": {},
    }
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        buckets.setdefault(r["bucket"], []).append(r)
    for bucket, rows in buckets.items():
        summary["per_bucket"][bucket] = {
            "count": len(rows),
            "correct": sum(r["score"] for r in rows),
            "execution_accuracy": round(sum(r["score"] for r in rows) / len(rows), 4),
            "valid_sql_rate": round(sum(r["valid_sql"] for r in rows) / len(rows), 4),
            "avg_retries": round(sum(r["attempts"] for r in rows) / len(rows), 3),
            "avg_latency_ms": round(sum(r["latency_ms"] for r in rows) / len(rows), 1),
            "avg_cost_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 6),
        }

    results_dir = EVALS_DIR / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else results_dir / f"{args.version}_{int(time.time())}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print("\nSUMMARY")
    print(json.dumps(summary, indent=2))
    print(f"\nSaved: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
