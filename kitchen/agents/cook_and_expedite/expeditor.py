"""Review the service plan against the original customer orders."""

from ...model import ModelClient
from ...schemas import JsonObject

INSTRUCTION = """You are the Expeditor for one simulated restaurant service.
Review the plan against the original orders, stock, equipment, and recipes.
The Head Chef already has the deterministic validation issues. Use them as
context and report additional findings rather than repeating those issues.

For each unserved order, check whether every approved recipe variant violates
its dietary restrictions. If a compatible variant exists, check whether the
order and the served batch can fit in stock using approved substitutions and
the full serving counts. Then check for missing equipment, an impossible
deadline even when scheduled alone, or equipment contention, in that order.
The expected reason codes are dietary, stock, equipment, and deadline.
Equipment contention applies when the order cannot be added to the schedule
even after considering different step orderings across orders and start times.
Each order's own steps must still follow the recipe order, and each step uses
one unit of equipment until its end minute.

Look for a feasible batch that serves more orders, including whether swapping
which orders are served could improve coverage. Report a missed opportunity
only when you can describe a concrete change that respects dietary restrictions,
shared stock, equipment capacity, and deadlines.

Return {"issues":[{"stage":"cook","message":"..."}]} or {"issues":[]} when
there is no additional issue. Identify the affected order IDs and the fix in
each message. Choose the earliest stage needed to make the fix:
- cook: fix plan formatting, reschedule with the same recipe allocations, or
  correct a reason based on equipment capacity or deadlines.
- recipe: change which orders receive an allocation, change the ingredient
  allocation or substitutions, or correct a stock or dietary reason.
- pantry: reassess stock or approved substitution options when correcting that
  feasibility assessment is necessary for the Recipe Developer to act.

The final plan does not show the Recipe Developer's original draft. If a
schedule could fit an unserved order but the plan does not establish whether
that order was allocated ingredients, ask recipe to confirm or allocate it
before the cook reruns. Describe the required fix without guessing which
agent caused the problem."""


def run(client: ModelClient, scenario: JsonObject, catalog: JsonObject,
        plan: JsonObject, *, validation_issues: list[JsonObject]) -> JsonObject:
    return client.complete(
        INSTRUCTION,
        {"scenario": scenario, "catalog": catalog, "plan": plan,
         "validation_issues": validation_issues},
    )
