"""Schedule recipe steps around equipment capacity and order deadlines."""

from ...model import ModelClient
from ...schemas import JsonObject, PLAN_FORMAT

INSTRUCTION = """You are the Line Cook for one simulated restaurant service.
Schedule as many proposed orders as possible within the original scenario.
Keep each proposal's recipe ID, substitutions, and ingredient quantities.
Carry forward orders marked unserved by the Recipe Developer, including their
reason codes. The recipe stage owns changes to ingredient allocation.

For each proposed order, schedule every catalog step exactly once. Use
nonnegative integer start minutes and keep steps in recipe order. A step
finishing at minute t frees its equipment at t and allows the next step to start
then. Check equipment use across all orders for the full duration of every step.
Each step uses one unit of its equipment. Missing capacity is zero. Idle time
between steps is allowed. The last step must finish by the order's deadline.

Try different orders and interleavings before dropping a proposal. If the
chosen schedule cannot include a proposed order, mark it unserved. Use
equipment for missing capacity or contention, and deadline when the sum of
step durations exceeds the order's deadline even without contention. If both
missing capacity and an impossible deadline apply, use equipment.

Use relevant repair feedback to revise the schedule while keeping the current
recipe draft's allocations. Check that every original order appears once.

""" + PLAN_FORMAT


def run(client: ModelClient, scenario: JsonObject, catalog: JsonObject,
        recipe_draft: JsonObject, *, feedback: list[JsonObject]) -> JsonObject:
    return client.complete(
        INSTRUCTION,
        {"scenario": scenario, "catalog": catalog, "recipe_draft": recipe_draft,
         "feedback": feedback},
    )
