"""Coordinate the specialist agents and route one round of repairs."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from importlib import import_module

from .agents.pantry_and_recipes import pantry_chef, recipe_developer
from .model import ModelClient, ModelOutputError
from .schemas import JsonObject, PlanRun
from .validator import plan_rank, validate

STAGES = ("pantry", "recipe", "cook")
Stage = Callable[..., JsonObject]
ROUTING_INSTRUCTION = """You are the Head Chef. Decide where one repair round
should begin. The selected stage and all downstream stages will rerun. Choose
pantry for a mistaken inventory or substitution assessment, recipe for a
dietary or allocation change, and cook for a scheduling or plan-format fix.
Consider the earliest cause when several issues are related. Respond with
{"stage":"pantry"} or the corresponding recipe or cook stage."""


class IntegrationError(RuntimeError):
    """A teammate's agent module is present but its entry point is unavailable."""


def _load_agent(name: str) -> Stage:
    module = import_module(f".agents.cook_and_expedite.{name}", __package__)
    run = getattr(module, "run", None)
    if not callable(run):
        raise IntegrationError(f"{name}.run is not implemented. See the teammate interface in README.md.")
    return run


def _review_issues(review: JsonObject) -> list[JsonObject]:
    issues = review.get("issues")
    if not isinstance(issues, list) or any(
        not isinstance(issue, dict)
        or issue.get("stage") not in STAGES
        or not isinstance(issue.get("message"), str)
        or not issue["message"].strip()
        for issue in issues
    ):
        raise ModelOutputError("Expeditor must return an issues array with a stage and message per issue.")
    return issues


@dataclass
class HeadChef:
    cook: Stage
    expeditor: Stage

    @classmethod
    def with_teammate_agents(cls) -> "HeadChef":
        return cls(_load_agent("line_cook"), _load_agent("expeditor"))

    def run(self, client: ModelClient, scenario: JsonObject, catalog: JsonObject, *,
            on_event: Callable[[JsonObject], None] | None = None) -> PlanRun:
        """Coordinate the service and optionally report progress as each stage runs."""
        trace: list[JsonObject] = []

        def emit(event: JsonObject) -> None:
            if on_event is not None:
                on_event(event)

        def record(event: JsonObject) -> None:
            trace.append(event)
            emit(event)

        def invoke(stage: str, round_number: int, run: Stage, *inputs: JsonObject,
                   **kwargs: list[JsonObject]) -> JsonObject:
            emit({"stage": stage, "round": round_number, "started": True})
            output = run(client, scenario, catalog, *inputs, **kwargs)
            record({"stage": stage, "round": round_number, "output": output})
            return output

        emit({"stage": "head_chef", "round": 0, "started": True})
        pantry = invoke("pantry", 0, pantry_chef.run, feedback=[])
        draft = invoke("recipe", 0, recipe_developer.run, pantry, feedback=[])
        initial = invoke("cook", 0, self.cook, draft, feedback=[])
        initial_report = validate(scenario, catalog, initial)
        errors = [asdict(issue) for issue in initial_report.issues]
        emit({"stage": "validator", "round": 0, "issues": errors})
        review = invoke("expeditor", 0, self.expeditor, initial, validation_issues=errors)
        feedback = errors + _review_issues(review)
        if not feedback:
            emit({"stage": "head_chef", "round": 0, "accepted_revision": False})
            return PlanRun(initial, initial, trace)

        emit({"stage": "head_chef", "round": 1, "started": True})
        route = client.complete(
            ROUTING_INSTRUCTION, {"scenario": scenario, "plan": initial, "issues": feedback}
        ).get("stage")
        # Restart early enough to address every reported issue.
        required_stage = min(STAGES.index(issue["stage"]) for issue in feedback)
        selected = min(required_stage, STAGES.index(route)) if route in STAGES else required_stage
        record({"stage": "head_chef", "round": 1,
                "restart_at": STAGES[selected], "issues": feedback})

        if selected == 0:
            pantry = invoke("pantry", 1, pantry_chef.run, feedback=feedback)
        if selected <= 1:
            draft = invoke("recipe", 1, recipe_developer.run, pantry, feedback=feedback)
        revised = invoke("cook", 1, self.cook, draft, feedback=feedback)
        revised_report = validate(scenario, catalog, revised)
        revised_errors = [asdict(issue) for issue in revised_report.issues]
        emit({"stage": "validator", "round": 1, "issues": revised_errors})
        revised_review = invoke("expeditor", 1, self.expeditor, revised,
                                validation_issues=revised_errors)

        initial_rank = (plan_rank(initial_report), -len(review["issues"]))
        revised_rank = (plan_rank(revised_report), -len(_review_issues(revised_review)))
        final = revised if revised_rank >= initial_rank else initial
        record({"stage": "head_chef", "round": 1, "accepted_revision": final is revised})
        return PlanRun(initial, final, trace)
