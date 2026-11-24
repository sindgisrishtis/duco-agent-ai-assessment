"""Mock insurer REST-style APIs (one instance per plan).

The agent never reads config/plans.json directly: it must call these endpoints, exactly like it would
call a real payer API.  `inject_faults=True` makes the first call of selected endpoints time out so the
agent's retry / recovery path is exercised.
"""
from __future__ import annotations

import copy
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "plans.json"


class InsurerAPIError(RuntimeError):
    pass


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(Path(path).read_text())


def working_days_between(start: date, end: date) -> int:
    days, d = 0, start
    while d < end:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days += 1
    return days


class MockInsurerAPI:
    FAULTY_ENDPOINTS = ("get_accumulators",)

    def __init__(self, plan_key: str, config: dict | None = None, inject_faults: bool = False, fault_failures: int = 1):
        cfg = config or load_config()
        self.key = plan_key
        self._p = copy.deepcopy(cfg["plans"][plan_key])
        self.policy_year = cfg["policy_year"]
        self.inject_faults = inject_faults
        self.fault_failures = fault_failures      # how many consecutive calls fail (>= retries => persistent outage)
        self._calls: dict[str, int] = {}

    def _maybe_fail(self, endpoint: str):
        self._calls[endpoint] = self._calls.get(endpoint, 0) + 1
        if self.inject_faults and endpoint in self.FAULTY_ENDPOINTS and self._calls[endpoint] <= self.fault_failures:
            raise InsurerAPIError(f"{self._p['insurer']} {endpoint}: 504 gateway timeout (simulated)")

    # ---- endpoints -----------------------------------------------------------------------
    def get_policy(self) -> dict:
        self._maybe_fail("get_policy")
        p = self._p
        return {"plan": self.key, "insurer": p["insurer"], "plan_name": p["plan_name"], "policy_no": p["policy_no"],
                "policyholder": p["policyholder"], "members": p["members"], "policy_year": self.policy_year}

    def get_eligibility(self, member: str, service_date: str) -> dict:
        self._maybe_fail("get_eligibility")
        m = self._p["members"].get(member)
        active = bool(m) and self.policy_year["start"] <= service_date <= self.policy_year["end"]
        return {"member": member, "active": active, "relationship": m["relationship"] if m else None,
                "member_id": m["member_id"] if m else None,
                "coverage_start": m["coverage_start"] if m else None,
                "is_policyholder": member == self._p["policyholder"],
                "policyholder_dob": self._p.get("policyholder_dob")}

    def get_benefit_rules(self) -> dict:
        self._maybe_fail("get_benefit_rules")
        p = self._p
        return {"sum_insured": Decimal(p["sum_insured"]), "family_deductible": Decimal(p["family_deductible"]),
                "insurer_coinsurance": Decimal(str(p["insurer_coinsurance"])),
                "family_oop_max": Decimal(p["family_oop_max"]), "cob_method": p["cob_method"],
                "pt_visit_limit": p["pt_visit_limit"], "allowed_ratio": Decimal(str(p["allowed_ratio"]))}

    def get_accumulators(self) -> dict:
        self._maybe_fail("get_accumulators")
        a = self._p["accumulators"]
        return {"deductible_met": Decimal(a["deductible_met"]), "oop_met": Decimal(a["oop_met"]),
                "sum_insured_used": Decimal(a["sum_insured_used"]), "pt_visits_used": dict(a["pt_visits_used"])}

    def get_allowed_amount(self, cpt: str, billed: Decimal) -> Decimal:
        self._maybe_fail("get_allowed_amount")
        return (billed * Decimal(str(self._p["allowed_ratio"]))).quantize(Decimal("0.01"))

    def check_preauth(self, cpt: str, member: str, service_date: str, visit_no: int | None = None,
                      today: str | None = None) -> dict:
        self._maybe_fail("check_preauth")
        pa = self._p["preauth"]
        res = {"cpt": cpt, "required": False, "reason": "", "lead_time_ok": None, "retro_window_days": pa["retro_auth_window_days"]}
        if cpt in pa["surgical_cpts"]:
            res["required"], res["reason"] = True, "planned surgical procedure requires prior authorization"
            if today:
                wd = working_days_between(date.fromisoformat(today), date.fromisoformat(service_date))
                res["working_days_to_service"] = wd
                res["lead_time_ok"] = wd >= pa["min_working_days_notice"]
                res["min_working_days_notice"] = pa["min_working_days_notice"]
        elif cpt in ("97161", "97110") and visit_no is not None and visit_no > pa["pt_preauth_after_visits"]:
            res["required"] = True
            res["reason"] = f"PT visit #{visit_no} exceeds the {pa['pt_preauth_after_visits']} visits allowed without authorization"
        return res

    def get_cob_clause(self) -> dict:
        self._maybe_fail("get_cob_clause")
        meaning = {
            "traditional": "As secondary, pays the full remaining patient balance (up to sum insured).",
            "standard": "As secondary, pays the lesser of its normal benefit and the remaining patient balance.",
            "non_duplication": "As secondary, pays its normal benefit MINUS what the primary already paid (never more than the remaining balance).",
        }
        m = self._p["cob_method"]
        return {"method": m, "meaning": meaning[m]}
