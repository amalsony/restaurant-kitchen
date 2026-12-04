"""Run the kitchen systems and save scored, per-scenario experiment logs."""

import argparse
import json
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from baselines import single_agent
from kitchen.head_chef import HeadChef, IntegrationError
from kitchen.model import ModelError, ModelOutputError, OpenAIClient
from kitchen.schemas import DATA_DIR, JsonObject, decode_json_object, read_json, read_jsonl

from .reference import answer_for
from .score import score_plan

PROJECT_ROOT = DATA_DIR.parent
AGENT_STAGES = {
    "head_chef": ("Head Chef", "Coordinating the kitchen."),
    "pantry": ("Pantry Chef", "Checking stock and approved substitutions."),
    "recipe": ("Recipe Developer", "Choosing recipes and allocating ingredients."),
    "cook": ("Line Cook", "Scheduling steps around equipment and deadlines."),
    "validator": ("Validator", ""),
    "expeditor": ("Expeditor", "Reviewing the service and any unserved orders."),
}


def _show_agent_event(event: JsonObject) -> None:
    stage = event["stage"]
    name, task = AGENT_STAGES[stage]
    repairing = event["round"] == 1
    phase = "Repair" if repairing else "First pass"
    label = f"[{phase}] {name}"
    if event.get("started"):
        if stage == "head_chef" and repairing:
            task = "Deciding where to restart after feedback."
        print(f"\n{label} | {task}", flush=True)
    elif "output" in event:
        output = json.dumps(event["output"], indent=2, ensure_ascii=False)
        print(f"{label} output\n{output}", flush=True)
    elif "restart_at" in event:
        restart, _ = AGENT_STAGES[event["restart_at"]]
        print(f"{label} | Restarting at {restart}.", flush=True)
    elif "accepted_revision" in event:
        plan = "revised plan" if event["accepted_revision"] else "first plan"
        print(f"{label} | Returning the {plan}.", flush=True)
    elif stage == "validator":
        issues = event["issues"]
        print(f"\n{label} | {len(issues)} plan violations detected.", flush=True)
        for issue in issues:
            print(f"  - {issue['message']}", flush=True)


def _input_scenario(record: JsonObject) -> JsonObject:
    return {key: record[key] for key in ("id", "stock", "equipment", "orders")}


def _score_run(row: JsonObject, scenario: JsonObject, catalog: JsonObject, answer: JsonObject,
               plan: JsonObject, initial: JsonObject | None) -> None:
    row["status"] = "scored"
    row["plan"] = plan
    row["score"] = score_plan(scenario, catalog, plan, answer)
    if initial is not None:
        row["initial_score"] = score_plan(scenario, catalog, initial, answer)


def _write_log(path: Path, rows: list[JsonObject]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            for row in rows:
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("system", choices=("multi", "single", "chatgpt", "prompt"))
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--id", help="Run a single scenario from the selected split.")
    parser.add_argument("--model", help="API model ID or the visible ChatGPT model or mode.")
    parser.add_argument("--replies", type=Path, help="Directory with ChatGPT replies named SCENARIO_ID.txt.")
    parser.add_argument("--timings", type=Path, help="Optional JSON mapping ChatGPT scenario IDs to seconds.")
    parser.add_argument("--run-date", type=date.fromisoformat, default=date.today(),
                        help="Date the plans were generated, in YYYY-MM-DD format.")
    parser.add_argument("--output", type=Path, help="Destination JSONL log.")
    parser.add_argument("--show-agents", action="store_true",
                        help="Stream agent tasks and JSON outputs during a multi-agent run.")
    args = parser.parse_args()
    if args.show_agents and args.system != "multi":
        parser.error("--show-agents requires the multi-agent system (multi).")

    catalog = read_json(DATA_DIR / "recipes.json")
    records = read_jsonl(DATA_DIR / f"{args.split}.jsonl")
    selected = [record for record in records if args.id is None or record["id"] == args.id]
    if not selected:
        parser.error(f"No scenario {args.id!r} in {args.split}.")
    if args.system == "prompt":
        if len(selected) != 1:
            parser.error("Select one scenario with --id to print a ChatGPT prompt.")
        template = (PROJECT_ROOT / "baselines" / "chatgpt_prompt.md").read_text(encoding="utf-8")
        payload = {"scenario": _input_scenario(selected[0]), "catalog": catalog}
        print(f"{template.rstrip()}\n\nScenario and recipe catalog\n\n{json.dumps(payload, indent=2)}")
        return

    teamwork = None
    if args.system == "multi":
        try:
            teamwork = HeadChef.with_teammate_agents()
        except IntegrationError as exc:
            parser.error(str(exc))

    if args.system == "chatgpt":
        if args.replies is None or not args.replies.is_dir() or not args.model:
            parser.error("ChatGPT imports require --replies with an existing directory and --model.")
        model = args.model
    else:
        model = args.model or os.environ.get("OPENAI_MODEL")
        if not model:
            parser.error("Provide --model or set OPENAI_MODEL for API runs.")
        if not os.environ.get("OPENAI_API_KEY"):
            parser.error("Set OPENAI_API_KEY for API runs.")

    timings = read_json(args.timings) if args.timings else {}
    if (not isinstance(timings, dict) or any(type(seconds) not in (float, int) or not 0 <= seconds < float("inf")
                                            for seconds in timings.values())):
        parser.error("Timings must map scenario IDs to finite, nonnegative seconds.")

    answers = read_json(DATA_DIR / "test_answer_key.json") if args.split == "test" else {}
    rows = []
    for record in selected:
        scenario = _input_scenario(record)
        case_id = record["id"]
        answer = answers[case_id] if args.split == "test" else answer_for(scenario, catalog)
        row: JsonObject = {
            "system": args.system, "split": args.split, "scenario_id": case_id,
            "category": record["category"], "model": model, "run_date": args.run_date.isoformat(),
            "elapsed_seconds": None, "usage": None, "initial_score": None,
        }
        if args.system == "chatgpt":
            row["elapsed_seconds"] = timings.get(case_id)
            reply_path = args.replies / f"{case_id}.txt"
            if reply_path.is_file():
                reply = reply_path.read_text(encoding="utf-8")
                try:
                    plan = decode_json_object(reply)
                except ValueError:
                    plan = {}
                    row["raw_reply"] = reply
                _score_run(row, scenario, catalog, answer, plan, None)
            else:
                row["status"] = "missing"
        else:
            client = OpenAIClient(model)
            started = perf_counter()
            try:
                if teamwork is not None:
                    if args.show_agents:
                        print(f"\n{case_id} | {len(scenario['orders'])} customer orders", flush=True)
                    result = teamwork.run(client, scenario, catalog,
                                          on_event=_show_agent_event if args.show_agents else None)
                else:
                    result = single_agent.run(client, scenario, catalog)
            except ModelOutputError as exc:
                row["output_error"] = str(exc)
                _score_run(row, scenario, catalog, answer, {}, None)
            except ModelError as exc:
                row.update(status="error", error=str(exc))
            else:
                _score_run(row, scenario, catalog, answer, result.plan, result.initial_plan)
                row["trace"] = result.trace
            row["elapsed_seconds"] = round(perf_counter() - started, 3)
            row["usage"] = asdict(client.usage)
        rows.append(row)
        outcome = row["status"]
        if outcome == "scored":
            score = row["score"]
            outcome = "passed" if score["passed"] else "failed"
            if args.show_agents:
                outcome += (f" | {score['valid_orders_served']}/{score['achievable_orders']} "
                            "achievable orders served")
        print(f"{case_id} {outcome}", flush=args.show_agents)

    suffix = f"-{args.id}" if args.id else ""
    output = args.output or PROJECT_ROOT / "results" / f"{args.split}-{args.system}{suffix}.jsonl"
    _write_log(output, rows)
    print(f"Saved {len(rows)} records to {output}.")
    if all(row["status"] != "scored" for row in rows):
        parser.exit(1, "No scenarios could be scored. See the experiment log.\n")


if __name__ == "__main__":
    main()
