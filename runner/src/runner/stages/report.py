"""Stage 6: Report.

Turns one run's files into one short summary that the dashboard (and later the batch view)
can read without opening the evaluator's files:

- summary.json: the run (dataset, times, stage durations), the chat result (answered /
  rate-limited / timed out, answer times), the evaluation (pass / partial / fail, pass
  rate, average, median, flow score), every turn (question, chat status, seconds,
  verdict, score, the judge's reason), the turns to look at (fail and partial), and a
  comparison with the previous run of the same dataset.
- summary.md: the same, for people to read.

The comparison only uses an earlier run that was evaluated with the same answer key
(answer_key.txt byte for byte), so turns are compared against the same correct answers.
The evaluator's LLM judge is not fully repeatable (1-3 verdicts flip on the same
conversation), so a small net change is reported as "within noise".

No chatbot or evaluator calls: it only reads files, so it can run again on an old run
(python -m runner run <dataset> --from report --run <run_id>).
"""

from __future__ import annotations

import json
import logging
import statistics
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import StageFailed
from ..paths import RunPaths
from ..run_record import RunRecord, TurnRecord, load_run, now_iso

if TYPE_CHECKING:
    from ..pipeline import RunContext

log = logging.getLogger("runner")

SUMMARY_SCHEMA_VERSION = 1
#: A verdict as a number, to tell "better" from "worse".
VERDICT_RANK = {"fail": 0, "partial": 1, "pass": 2}
#: Net verdict steps (fail -> partial = +1, fail -> pass = +2, ...) the evaluator's judge
#: can produce on its own: seen 9.12, the same conversation evaluated twice moved 3 turns
#: by one step each.
NOISE_STEPS = 3
#: The judge's reason is cut to this length (the full text stays in evaluation.json).
REASON_CHARS = 300


def run(ctx: RunContext) -> dict[str, Any]:
    summary = build_summary(ctx.run, ctx.journal.record, ctx.settings.data_dir)
    _write_json(ctx.run.summary_json, summary)
    ctx.run.summary_md.write_text(render_markdown(summary), encoding="utf-8")
    ctx.journal.stage("report").outputs = [ctx.run.summary_json.name, ctx.run.summary_md.name]
    _log_summary(summary)
    comparison = summary["comparison"]
    return {
        "compared_with": comparison["run_id"] if comparison else None,
        "trend": comparison["trend"] if comparison else None,
        "look_at": [t["number"] for t in summary["look_at"]],
    }


# --- building the summary -----------------------------------------------------------


def build_summary(run: RunPaths, record: RunRecord, data_dir: Path) -> dict[str, Any]:
    raw = _read_evaluation(run.evaluation_json)
    evaluation = _evaluation(raw, record)
    turns = _turns(record.turns, raw.get("turns") or [])
    return {
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "generated_at": now_iso(),
        "dataset": record.shop,
        "run_id": record.run_id,
        "started_at": record.started_at,
        "stages": {
            sid: {"status": record.stages[sid].status, "duration_s": record.stages[sid].duration_s}
            for sid in ("chat", "evaluate")
        },
        "chat": _chat(record),
        "evaluation": evaluation,
        "turns": turns,
        "look_at": [t for t in turns if t["verdict"] in ("fail", "partial")],
        "comparison": _compare(run, record, turns, evaluation["pass_rate"], data_dir),
    }


def _read_evaluation(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise StageFailed(f"{path.name} not found: stage 5 (evaluate) has not run for this run")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise StageFailed(f"{path.name} is not valid JSON: {exc}") from exc


def _chat(record: RunRecord) -> dict[str, Any]:
    turns = record.turns
    counts = {s: sum(1 for t in turns if t.status == s) for s in ("answered", "rate_limited", "timeout", "failed")}
    seconds = [t.seconds for t in turns if t.status == "answered" and t.seconds is not None]
    return {
        "turns": len(turns),
        **counts,
        "seconds": (
            {
                "mean": round(statistics.fmean(seconds), 2),
                "median": round(statistics.median(seconds), 2),
                "max": max(seconds),
            }
            if seconds
            else None
        ),
    }


def _evaluation(raw: dict[str, Any], record: RunRecord) -> dict[str, Any]:
    summary = raw.get("summary") or {}
    eval_turns = raw.get("turns") or []
    verdicts = summary.get("verdict_counts") or {
        v: sum(1 for t in eval_turns if t.get("verdict") == v) for v in VERDICT_RANK
    }
    conversations = summary.get("conversations") or []
    flow = conversations[0].get("flow") if len(conversations) == 1 else None
    details = record.stages["evaluate"].details
    total = summary.get("total_turns", len(eval_turns))
    pass_rate = summary.get("pass_rate")
    if pass_rate is None and total:
        pass_rate = round(verdicts.get("pass", 0) / total, 4)
    return {
        "evaluator_run_id": details.get("evaluator_run_id") or (raw.get("run") or {}).get("id"),
        "turns": total,
        "pass": verdicts.get("pass", 0),
        "partial": verdicts.get("partial", 0),
        "fail": verdicts.get("fail", 0),
        "pass_rate": pass_rate,
        "avg_score": summary.get("avg_score"),
        "median_score": summary.get("median_score"),
        "flow_score": flow.get("score") if isinstance(flow, dict) else None,
    }


def _turns(records: list[TurnRecord], eval_turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per typed turn. The evaluator numbers turns by their position in the
    conversation (1..n); the run record says which Q&A turn each position was."""
    by_position = sorted(eval_turns, key=lambda t: t.get("turn_index", 0))
    rows = []
    for i, rec in enumerate(records):
        ev = by_position[i] if i < len(by_position) else {}
        judge = (ev.get("details") or {}).get("llm_judge") or {}
        rows.append(
            {
                "number": rec.number,
                "customer": rec.customer,
                "chat_status": rec.status,
                "seconds": rec.seconds,
                "verdict": ev.get("verdict"),
                "score": ev.get("final_score"),
                "reason": _cut(judge.get("reason")),
                "gates": ev.get("gates") or [],
            }
        )
    return rows


# --- comparing with the previous run --------------------------------------------------


def _compare(
    run: RunPaths, record: RunRecord, turns: list[dict[str, Any]], pass_rate: float | None, data_dir: Path
) -> dict[str, Any] | None:
    previous = _previous_run(run, record, data_dir)
    if previous is None:
        return None
    prev_run, prev_record, prev_raw = previous
    prev_turns = _turns(prev_record.turns, prev_raw.get("turns") or [])
    prev_rate = _evaluation(prev_raw, prev_record)["pass_rate"]
    before = {t["number"]: t["verdict"] for t in prev_turns if t["verdict"] in VERDICT_RANK}

    better, worse, steps = [], [], 0
    for t in turns:
        old, new = before.get(t["number"]), t["verdict"]
        if old is None or new not in VERDICT_RANK or old == new:
            continue
        diff = VERDICT_RANK[new] - VERDICT_RANK[old]
        steps += diff
        (better if diff > 0 else worse).append({"number": t["number"], "before": old, "now": new})

    if not better and not worse:
        trend = "same"
    elif abs(steps) <= NOISE_STEPS:
        trend = "within noise"
    else:
        trend = "better" if steps > 0 else "worse"
    return {
        "run_id": prev_record.run_id,
        "pass_rate_before": prev_rate,
        "pass_rate_change": round(pass_rate - prev_rate, 4) if pass_rate is not None and prev_rate is not None else None,
        "better": better,
        "worse": worse,
        "net_steps": steps,
        "trend": trend,
        "still_failing": [t["number"] for t in turns if t["verdict"] == "fail" and before.get(t["number"]) == "fail"],
    }


def _previous_run(run: RunPaths, record: RunRecord, data_dir: Path) -> tuple[RunPaths, RunRecord, dict[str, Any]] | None:
    """The latest earlier run of the dataset that was evaluated with the same answer key."""
    key = run.root / "answer_key.txt"
    base = data_dir / "runs" / record.shop
    if not key.is_file() or not base.is_dir():
        return None
    key_bytes = key.read_bytes()
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        if folder.name >= run.root.name:
            continue  # only earlier runs (run ids sort by time)
        candidate = RunPaths(folder)
        other_key = folder / "answer_key.txt"
        if not (candidate.evaluation_json.is_file() and candidate.run_json.is_file() and other_key.is_file()):
            continue
        if other_key.read_bytes() != key_bytes:
            continue
        try:
            raw = json.loads(candidate.evaluation_json.read_text(encoding="utf-8"))
            return candidate, load_run(candidate.run_json), raw
        except (OSError, ValueError, KeyError, TypeError):
            continue  # a broken old run is skipped, not a reason to fail this one
    return None


# --- output ---------------------------------------------------------------------------


def render_markdown(s: dict[str, Any]) -> str:
    ev, chat, cmp_ = s["evaluation"], s["chat"], s["comparison"]
    lines = [
        f"# Run {s['dataset']} / {s['run_id']}",
        "",
        f"Started {s['started_at']}. Chat {_dur(s['stages']['chat']['duration_s'])}, "
        f"evaluation {_dur(s['stages']['evaluate']['duration_s'])}.",
        "",
        "## Result",
        "",
        "| | |",
        "|---|---|",
        f"| pass / partial / fail | {ev['pass']} / {ev['partial']} / {ev['fail']} |",
        f"| pass rate | {_pct(ev['pass_rate'])} |",
        f"| average / median score | {_num(ev['avg_score'])} / {_num(ev['median_score'])} |",
        f"| flow score | {_num(ev['flow_score'])} |",
        f"| chat | {chat['answered']} answered, {chat['rate_limited']} rate-limited, "
        f"{chat['timeout']} timed out, {chat['failed']} failed |",
    ]
    if chat["seconds"]:
        sec = chat["seconds"]
        lines.append(f"| answer time | mean {sec['mean']} s, median {sec['median']} s, max {sec['max']} s |")

    lines += ["", "## Compared with the previous run", ""]
    if cmp_:
        lines.append(
            f"Run `{cmp_['run_id']}` (same answer key): pass rate {_pct(cmp_['pass_rate_before'])} → "
            f"{_pct(ev['pass_rate'])}, **{cmp_['trend']}** (net {cmp_['net_steps']:+d} verdict steps; "
            f"up to ±{NOISE_STEPS} can come from the evaluator's judge alone)."
        )
        if cmp_["better"]:
            lines.append("- Better: " + ", ".join(_change(c) for c in cmp_["better"]))
        if cmp_["worse"]:
            lines.append("- Worse: " + ", ".join(_change(c) for c in cmp_["worse"]))
        if cmp_["still_failing"]:
            lines.append("- Still failing: turns " + ", ".join(str(n) for n in cmp_["still_failing"]))
    else:
        lines.append("No earlier run with the same answer key.")

    lines += ["", "## Turns to look at", ""]
    if s["look_at"]:
        lines += ["| Turn | Verdict | Score | Customer | Judge's reason |", "|---|---|---|---|---|"]
        for t in s["look_at"]:
            note = " (not tested: rate-limited)" if t["chat_status"] == "rate_limited" else ""
            lines.append(
                f"| {t['number']} | {t['verdict']}{note} | {_num(t['score'])} | {_cell(t['customer'])} | "
                f"{_cell(t['reason'] or '')} |"
            )
    else:
        lines.append("None: every turn passed.")
    return "\n".join(lines) + "\n"


def _log_summary(s: dict[str, Any]) -> None:
    ev, cmp_ = s["evaluation"], s["comparison"]
    line = f"summary: {ev['pass']} pass / {ev['partial']} partial / {ev['fail']} fail ({_pct(ev['pass_rate'])})"
    if cmp_:
        line += f"; {cmp_['trend']} vs {cmp_['run_id']} (net {cmp_['net_steps']:+d} verdict steps)"
    log.info(line)
    fails = [t for t in s["look_at"] if t["verdict"] == "fail"]
    if fails:
        log.info("failing: %s", "; ".join(f"turn {t['number']} ({_cut(t['customer'], 40)})" for t in fails))
    log.info("saved summary.json, summary.md")


def _write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _cut(text: str | None, limit: int = REASON_CHARS) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _change(c: dict[str, Any]) -> str:
    return f"turn {c['number']} ({c['before']} → {c['now']})"


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{float(value) * 100:.1f}%"


def _num(value: Any) -> str:
    return "n/a" if value is None else f"{float(value):.3f}".rstrip("0").rstrip(".")


def _dur(seconds: Any) -> str:
    if seconds is None:
        return "n/a"
    m, s = divmod(int(round(seconds)), 60)
    return f"{m} min {s} s" if m else f"{s} s"
