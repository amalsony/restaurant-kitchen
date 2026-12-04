# Restaurant Kitchen

Restaurant Kitchen simulates a dinner service with limited inventory, shared
equipment, dietary restrictions, and deadlines. It compares a kitchen of
specialist agents with one generalist API agent and the ChatGPT web interface.
The experiment measures whether delegation improves valid order fulfillment and
what it costs in time and model usage.

## Project layout

| Path | Purpose |
| --- | --- |
| `kitchen/head_chef.py` | Delegate work, review the proposed plan, and route one repair round. |
| `kitchen/agents/pantry_and_recipes/` | Pantry Chef and Recipe Developer. |
| `kitchen/agents/cook_and_expedite/` | Teammate-owned Line Cook and Expeditor module entry points. |
| `kitchen/schemas.py` and `kitchen/validator.py` | Shared JSON formats and deterministic plan validation. |
| `data/` | Eight recipes, eight development scenarios, 24 held-out scenarios, and the answer key. |
| `baselines/` | Single-agent API baseline and ChatGPT web prompt. |
| `evaluation/` | Experiment runner, scoring, and offline reference search. |
| `results/` | Per-scenario logs and report figures. |

## Kitchen workflow

The **Pantry Chef** identifies feasible ingredients, substitutions, and shared
stock conflicts. The **Recipe Developer** proposes recipe variants and
allocates ingredients across the batch. The **Line Cook** schedules every step
of the proposed orders. The validator checks the resulting plan, and the
**Expeditor** reviews it against the original orders, including whether another
order could be served or an unserved reason is questionable.

When a problem is flagged, the **Head Chef** chooses where to restart.
The selected stage and every downstream stage run again using the same
starting snapshot and the feedback. A verified issue reaches its owner even if
the routing decision selects a later stage. The Head Chef compares the two
plans using validation, order coverage, and the Expeditor's unresolved issues.
The trace records what each stage did and whether the revision was accepted.

## Teammate interface

The Head Chef imports a top-level `run` function from each module. Both receive
a `client` with `complete(instruction, payload)` for JSON completions. The
`scenario` and `catalog` inputs are the same dictionaries used by the baselines
and validator. Treat both as read-only.

```python
# kitchen/agents/cook_and_expedite/line_cook.py
def run(client, scenario, catalog, recipe_draft, *, feedback):
    ...

# kitchen/agents/cook_and_expedite/expeditor.py
def run(client, scenario, catalog, plan, *, validation_issues):
    ...
```

The Recipe Developer passes the Line Cook an `orders` array. Each entry has
`order_id` and either `status: "proposed"` with `recipe_id`, `substitutions`,
and `ingredients`, or `status: "unserved"` with a `reason` code. The Line Cook
returns the **final plan format** below, adding scheduled steps and marking
proposed orders as served when they fit. If changing the recipe allocation
would help, the Expeditor can ask the Head Chef to restart at the recipe stage.
The first Line Cook call receives an empty `feedback` list. Repair calls receive
validator and Expeditor issues in that list.

The Expeditor returns `{"issues": []}` when the plan needs no revision.
Each issue has a `stage` (`pantry`, `recipe`, or `cook`) and a `message`
describing the fix. Entries in `validation_issues` also contain a machine-readable
`code` and affected `order_ids`. The Expeditor should inspect valid-looking plans
for missed orders and check the reasons supplied for unserved orders.

### Final plan format

```json
{
  "orders": [
    {
      "order_id": "o1",
      "status": "served",
      "recipe_id": "tomato_pasta",
      "substitutions": {"pasta": "gf_pasta"},
      "ingredients": {"gf_pasta": 2, "tomato": 2, "oil": 1},
      "steps": [
        {"step_id": "prep", "start": 0},
        {"step_id": "simmer", "start": 2},
        {"step_id": "plate", "start": 8}
      ]
    },
    {"order_id": "o2", "status": "unserved", "reason": "stock"}
  ]
}
```

A scenario contains `stock`, `equipment`, and `orders`. Each order contains
`id`, `dish`, `servings`, `deadline`, and an `avoid` array of dietary tags.
Quantities are integer units of each ingredient. Catalog quantities are per
serving. A substitution replaces the full quantity of an ingredient in an
order. Step durations apply to the entire order and stay fixed for approved
substitutions. Steps consume one unit of their specified equipment for
`[start, start + minutes)` and follow the recipe's listed order. Missing stock
or capacity is zero.

Use one entry per original order and one code per unserved reason. The
reference key tests dietary compatibility first, then shared stock, then
equipment and timing. Equipment covers missing or oversubscribed equipment.
Deadline covers a chain of steps that takes too long even without contention.

## Run the experiment

Use Python 3.11 or newer from the repository root. The project uses the
standard library. Run the offline fixture check without credentials.

```sh
python3 -m evaluation.reference --check
```

Set `OPENAI_API_KEY` in your environment and pass the same JSON-capable API
model to both API systems with `--model` or `OPENAI_MODEL`. Start with the
development split. The multi-agent system needs both teammate entry points
before it can run.

```sh
python3 -m evaluation.run single --split dev --id dev-01 --model YOUR_MODEL
python3 -m evaluation.run single --split test --model YOUR_MODEL
python3 -m evaluation.run multi --split test --model YOUR_MODEL
```

For a live demo, run one scenario and display each agent’s task and JSON output
as it happens. The trace also shows validation feedback and any repair decision.

```sh
python3 -m evaluation.run multi --split dev --id dev-05 --model YOUR_MODEL --show-agents
```

For the web baseline, generate one prompt per case. Paste each into a fresh
ChatGPT chat and save its first reply as `SCENARIO_ID.txt` in a replies
directory. Record elapsed seconds from sending the prompt to the completed
reply if you want to compare latency. Supply an optional `--timings` JSON file
mapping case IDs to seconds.

```sh
python3 -m evaluation.run prompt --split test --id test-19
python3 -m evaluation.run chatgpt --split test --replies results/web-replies --model MODEL_OR_MODE
python3 -m evaluation.score results/test-single.jsonl results/test-multi.jsonl results/test-chatgpt.jsonl
```

Use `--run-date YYYY-MM-DD` to document the date the web replies were generated
if it differs from the import date. Logs are written under `results/` by default.
Use `--output` to retain separate experiment runs.

## Dataset and scoring

The cases are synthetic time-zero snapshots with one to three orders. The test
split has six cases each for routine service, stock shortages, dietary
restrictions, and equipment contention. The answer key records the largest
feasible batch, every feasible served-order set of that size, and a schedule
that demonstrates one of those sets. The reference search labels the dataset
and stays outside the agent workflow. It can rebuild the checked-in key with
`python3 -m evaluation.reference`.

A scenario passes when the plan satisfies all hard constraints, serves the
maximum feasible number of orders, and gives the accepted reason for each
unserved order. Coverage counts the largest jointly feasible subset of the
returned served entries without changing their recipes, quantities, or
scheduled times. The summary includes coverage, violations, recovered cases,
latency, model usage, and the number of scored cases. Paired comparisons use
cases with a scored output from each system.

Use the development split for prompt revisions. The API systems use the same
model and receive the same inputs. Each can review its first plan once with
the same validator. The web interface is a one-reply comparison. Report
external failures and missing replies alongside accuracy. The evaluator has no
live benchmark measurements yet.
