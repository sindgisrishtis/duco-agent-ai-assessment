"""Planner for DuCO-Agent.

Responsibilities (all of them visible in the trace):

* make_plan()        - turn the user's goals into an explicit, versioned plan (goals -> steps, with reasons)
* refine()           - re-plan once the request has been understood (e.g. skip letters nobody asked for)
* select()           - dynamic tool/skill selection: among the skills whose preconditions hold, pick the one with the
                       best score (priority + how much work it unblocks - penalty for earlier failures) and explain why
* initial_strategy() - choose the first OCR strategy from measured image quality instead of always using the same one
* next_strategy()    - after a validation failure, choose the *most promising untried* OCR strategy for that failure profile
* score_attempt()    - quality score of an extraction attempt, so the best attempt can be kept if all of them are imperfect

Everything is deterministic and rule-based (no LLM), which keeps runs reproducible and testable offline.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# goal -> skills that serve it (documentation + pruning)
GOAL_SKILLS = {
    "understand_request": ["read_query"],
    "ingest_documents": ["extract_invoice", "extract_estimate", "extract_mri", "validate_documents"],
    "code_services": ["infer_codes", "build_claims"],
    "coordinate_benefits": ["fetch_plan_data", "determine_cob_order"],
    "check_authorizations": ["check_preauth"],
    "optimize_cost": ["optimize", "audit"],
    "deliver_results": ["generate_outputs"],
}

STEP_WHY = {
    "read_query": "understand what the patients are asking",
    "extract_invoice": "read the scanned PT invoice (unstructured image)",
    "extract_estimate": "read the surgeon's estimate (image)",
    "extract_mri": "read the MRI report (PDF) to corroborate the surgical codes",
    "validate_documents": "reflect: check arithmetic and cross-document consistency before trusting the numbers",
    "infer_codes": "the invoice prints no codes - infer CPT/ICD-10 with confidence",
    "build_claims": "turn documents into adjudicable claims (one line per PT visit)",
    "fetch_plan_data": "call each insurer's API for rules and accumulators",
    "determine_cob_order": "decide primary vs secondary payer for each patient",
    "check_preauth": "find which services need (retro-)authorization and deadlines",
    "optimize": "simulate every claim order, what-ifs and COB-clause sensitivity",
    "audit": "reflect: independently re-check the arithmetic",
    "generate_outputs": "produce report, letters, cost-flow diagram and briefing",
}


@dataclass
class PlanStep:
    skill: str
    goal: str
    why: str
    status: str = "pending"        # pending | running | done | redo | failed
    runs: int = 0


@dataclass
class Plan:
    version: int = 1
    goals: list = field(default_factory=list)
    steps: dict = field(default_factory=dict)
    components: dict = field(default_factory=lambda: {"letters": True, "briefing": True, "cost_flow": True})
    history: list = field(default_factory=list)

    def active(self) -> set:
        return set(self.steps)

    def as_rows(self) -> list[dict]:
        return [{"step": s.skill, "goal": s.goal, "why": s.why, "status": s.status, "runs": s.runs} for s in self.steps.values()]


class Planner:
    # ------------------------------------------------------------------ plan creation / refinement
    def make_plan(self) -> Plan:
        plan = Plan(goals=list(GOAL_SKILLS))
        for goal, skills in GOAL_SKILLS.items():
            for sk in skills:
                plan.steps[sk] = PlanStep(sk, goal, STEP_WHY[sk])
        plan.history.append("v1: initial plan - full workflow, request not yet understood")
        return plan

    def refine(self, plan: Plan, query: dict) -> str | None:
        """Re-plan after reading the request. Returns a description of the change, or None if nothing changed."""
        intents = query.get("intents", {})
        if not any(intents.values()):
            return None                                   # unclear request -> keep the full plan (safest)
        changes = []
        if not intents.get("preauth_letters") and plan.components["letters"]:
            plan.components["letters"] = False
            changes.append("letters not requested -> skipped")
        if intents.get("preauth_letters"):
            changes.append("pre-auth letters requested -> letters stay in plan")
        if intents.get("out_of_pocket"):
            changes.append("out-of-pocket estimate requested -> optimisation + audit are mandatory")
        if intents.get("coordination_order"):
            changes.append("coordination order requested -> COB determination is a primary goal")
        plan.version += 1
        msg = f"v{plan.version}: " + "; ".join(changes)
        plan.history.append(msg)
        return msg

    def replan_note(self, plan: Plan, note: str) -> str:
        plan.version += 1
        msg = f"v{plan.version}: {note}"
        plan.history.append(msg)
        return msg

    # ------------------------------------------------------------------ dynamic skill selection
    def select(self, ready: list, all_skills: list, facts: dict, plan: Plan, failures: dict):
        """Pick the next skill among `ready` ones. Returns (skill, rationale)."""
        pending = [s for s in all_skills if s.name in plan.steps and not s.provides <= facts.keys()]
        scored = []
        for s in ready:
            unblocks = sum(1 for o in pending if o is not s and (o.requires & s.provides))
            score = s.priority + 5 * unblocks - 20 * failures.get(s.name, 0)
            scored.append((score, s, unblocks))
        scored.sort(key=lambda t: -t[0])
        best = scored[0]
        why = f"chose '{best[1].name}' (score {best[0]}: priority {best[1].priority}, unblocks {best[2]} step(s))"
        if len(scored) > 1:
            why += "; also ready: " + ", ".join(f"{s.name}={sc}" for sc, s, _ in scored[1:])
        return best[1], why

    # ------------------------------------------------------------------ OCR strategy selection
    def initial_strategy(self, quality: dict) -> tuple[int, str]:
        if quality["sharpness"] < 4 or quality["contrast"] < 30:
            return 2, (
                f"blurry/low-contrast scan "
                f"(sharpness {quality['sharpness']}, contrast {quality['contrast']}) "
                "-> sharpen+binarise"
            )

        if quality["min_side"] < 1000:
            return 1, (
                f"low resolution ({quality['width']}x{quality['height']}) "
                "-> upscale+autocontrast"
            )   

        return 0, (
            f"clean image ({quality['width']}x{quality['height']}, "
            f"sharpness {quality['sharpness']}) -> plain grayscale OCR"
        )

    def next_strategy(self, issues: list[dict], tried: set, n_strategies: int = 4) -> tuple[int | None, str]:
        text = " ".join(i["msg"].lower() for i in issues if i.get("retry"))
        structural = any(k in text for k in ("no invoice line", "no dates", "no cpt", "total not found", "not found"))
        order = [2, 3, 1, 0] if structural else [1, 2, 3, 0]
        profile = "structural (missing lines/dates)" if structural else "arithmetic (qty/total mismatch)"
        for idx in order + [4]:                      # 4 = simulated sidecar transcript (only offered when n_strategies > 4)
            if idx < n_strategies and idx not in tried:
                return idx, f"failure profile: {profile}; most promising untried strategy = {idx}"
        return None, f"failure profile: {profile}; every strategy already tried"

    @staticmethod
    def score_attempt(issues: list[dict]) -> int:
        score = 100
        for i in issues:
            score -= 30 if i["severity"] == "error" else (8 if i["severity"] == "warn" else 0)
        return max(score, 0)
