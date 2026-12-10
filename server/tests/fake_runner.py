"""Stands in for `python -m runner` in the server tests: prints the runner's log lines and
writes run.json and summary.json like it. FAKE_RUNNER_MODE=fail_evaluate fails stage 5;
FAKE_RUNNER_MODE=rate_limit has turn 2 refused by a rate limit."""

import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
dataset = args[1]
turns = 3
if "--turns" in args:
    turns = int(args[args.index("--turns") + 1].split("-")[1])
mode = os.environ.get("FAKE_RUNNER_MODE", "")
run_dir = Path(os.environ["KC_DATA_DIR"]) / "runs" / dataset / "2026-12-09_120000"
run_dir.mkdir(parents=True, exist_ok=True)

stages = {s: {"status": "pending", "started_at": None, "finished_at": None, "error": None}
          for s in ("scrape", "qa", "load", "chat", "evaluate", "report")}
record = {"shop": dataset, "run_id": run_dir.name, "status": "running", "stages": stages,
          "started_at": "2026-12-09T12:00:00+06:00",
          "turns": [{"number": n, "customer": f"q{n}", "status": "pending", "seconds": None}
                    for n in range(1, turns + 1)]}


def save():
    (run_dir / "KNOVIA_CART_run.json").write_text(json.dumps(record), encoding="utf-8")


def say(text):
    print(text, flush=True)


say(f"run {dataset}/{run_dir.name}: {turns} of 3 turns, from stage 'chat'")
say("stage chat: started")
for n in range(1, turns + 1):
    say(f"turn {n}/{turns} (qa turn {n}): q{n}")
    if mode == "rate_limit" and n == 2:
        # As chat_run.py: the refusal is timed, recorded, then the run slows down and cools down.
        record["turns"][n - 1].update(status="rate_limited", seconds=0.9)
        say("  refused by a rate limit; the answer was not tested")
        say("  slowing down to at most 3 lines per minute for the rest of the run")
        say("  cooling down 0 s before the next line")
        continue
    say("  answered in 2.5 s")
    record["turns"][n - 1].update(status="answered", seconds=2.5)
stages["chat"].update(status="done", started_at="2026-12-09T12:00:01+06:00",
                      finished_at="2026-12-09T12:00:09+06:00")
(run_dir / "KNOVIA_CART_conversation.json").write_text("{}", encoding="utf-8")
say("stage chat: done")
say("stage evaluate: started")
if mode == "fail_evaluate":
    stages["evaluate"].update(status="failed", error="no evaluator address: set KC_EVALUATOR_URL")
    record.update(status="failed", error="stage 'evaluate' failed")
    save()
    say("stage evaluate: failed: no evaluator address: set KC_EVALUATOR_URL")
    say("FAILED: stage 'evaluate' failed")
    sys.exit(1)
say(f"uploaded conversation.json: upload 6ad1999b4ff6, {turns} turns (export format)")
say("evaluation a104f7c5c31d started")
say("  evaluator: running 15% Loading NLI model")
say(f"  evaluator: running 36% LLM judge graded 1/{turns} turns")
say(f"  evaluator: running 79% Scored {turns}/{turns} turns")
say("  evaluator: completed 100% ")
stages["evaluate"].update(status="done")
(run_dir / "KNOVIA_CART_evaluation_report.pdf").write_bytes(b"%PDF-1.4")
say("saved evaluation.json, evaluation.csv, evaluation_report.pdf")
say("stage evaluate: done")
say("stage report: started")
stages["report"].update(status="done")
summary = {
    "evaluation": {"turns": turns, "pass": turns - 1, "partial": 1, "fail": 0,
                   "pass_rate": (turns - 1) / turns, "avg_score": 0.7, "median_score": 0.75},
    "chat": {"turns": turns, "answered": turns},
    "turns": [{"number": n, "verdict": "pass" if n > 1 else "partial", "score": 0.75, "reason": "ok"}
              for n in range(1, turns + 1)],
    "comparison": None,
}
(run_dir / "KNOVIA_CART_summary.json").write_text(json.dumps(summary), encoding="utf-8")
say("stage report: done")
record["status"] = "completed"
save()
say("OK: completed")
