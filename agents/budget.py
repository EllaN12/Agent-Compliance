"""Spend guard for a public demo.

Two layers protect the bill, and this is the softer one:

  1. A spend limit set in the Claude Console, ideally on a dedicated workspace. That is
     the authoritative cap - when it is reached the API itself refuses requests, so no
     bug here can spend past it. Set it at Settings > Billing > Spend limits.
  2. This module, which stops the app before that happens, so a visitor sees a clear
     message rather than an HTTP 400 from the API, and so a single session cannot consume
     a month's budget on its own.

Spend is computed from the audit trail the harness already writes, so the observability
layer pays for itself twice. The estimate is deliberately conservative: cache reads are
billed at the full input rate here because the trail does not separate them, which
over-states spend and therefore trips the guard early rather than late.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone

from .harness import AuditLog

# USD per million tokens (input, output). Kept small and explicit rather than fetched.
PRICES = {
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-haiku-4-5": (1.00, 5.00),
}
DEFAULT_PRICE = PRICES["claude-opus-5"]      # unknown model: price it as the dearest

CAP_MONTH = float(os.environ.get("SPEND_CAP_USD_MONTH", "0") or 0)   # 0 = no app-level cap
CAP_DAY = float(os.environ.get("SPEND_CAP_USD_DAY", "0") or 0)
MAX_TURNS_PER_SESSION = int(os.environ.get("MAX_TURNS_PER_SESSION", "0") or 0)


def _price(model: str | None) -> tuple[float, float]:
    return PRICES.get(model or "", DEFAULT_PRICE)


def spend_since(audit: AuditLog, since: datetime, model: str | None = None) -> float:
    """USD spent on model calls recorded at or after `since`."""
    rate_in, rate_out = _price(model)
    total = 0.0
    for row in audit.read():
        if row.get("span") != "model":
            continue
        ts = row.get("ts")
        if not ts or datetime.fromisoformat(ts) < since:
            continue
        total += (row.get("input_tokens") or 0) / 1e6 * rate_in
        total += (row.get("output_tokens") or 0) / 1e6 * rate_out
    return round(total, 4)


@dataclass
class BudgetStatus:
    day_spend: float
    month_spend: float
    cap_day: float
    cap_month: float
    turns_this_session: int
    max_turns: int
    allowed: bool
    reason: str = ""

    @property
    def month_remaining(self) -> float | None:
        return round(self.cap_month - self.month_spend, 2) if self.cap_month else None


def check_budget(audit: AuditLog, model: str | None = None, turns_this_session: int = 0) -> BudgetStatus:
    """Decide whether another turn may run. Caps of 0 mean 'not enforced here'."""
    now = datetime.now(timezone.utc)
    day = spend_since(audit, now.replace(hour=0, minute=0, second=0, microsecond=0), model)
    month = spend_since(audit, now.replace(day=1, hour=0, minute=0, second=0, microsecond=0), model)

    allowed, reason = True, ""
    if MAX_TURNS_PER_SESSION and turns_this_session >= MAX_TURNS_PER_SESSION:
        allowed, reason = False, (
            f"This session has reached its limit of {MAX_TURNS_PER_SESSION} questions. "
            "Start a new conversation to continue.")
    elif CAP_DAY and day >= CAP_DAY:
        allowed, reason = False, (
            f"The demo has reached its daily budget of ${CAP_DAY:.2f}. It resets at midnight UTC.")
    elif CAP_MONTH and month >= CAP_MONTH:
        allowed, reason = False, (
            f"The demo has reached its monthly budget of ${CAP_MONTH:.2f}.")

    return BudgetStatus(day, month, CAP_DAY, CAP_MONTH, turns_this_session,
                        MAX_TURNS_PER_SESSION, allowed, reason)
