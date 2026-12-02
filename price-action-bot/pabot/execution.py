"""Order safety rules shared by the future paper and IBKR executors (P4/P5).

P1 ships only the parts that must hold no matter which broker is used:
- every order is a bracket (entry + stop + target) - a position without a
  stop cannot be expressed;
- a stop may be tightened but never widened;
- live trading refuses to start unless every gate passes.

The IBKR adapter (ib_async / TWS API, paper port 7497 first) is P4 work and
deliberately not written yet.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

LIVE_CONFIRM_ENV = "PABOT_LIVE_CONFIRM"
LIVE_CONFIRM_VALUE = "I_ACCEPT_REAL_MONEY_RISK"
STOP_FILE = "STOP"


class OrderRejected(ValueError):
    pass


class LiveNotAllowed(RuntimeError):
    pass


@dataclass(frozen=True)
class Bracket:
    side: str  # long | short
    qty: int
    entry: float  # reference price (market) or limit
    stop: float
    target: float

    def __post_init__(self) -> None:
        if self.side not in ("long", "short"):
            raise OrderRejected(f"bad side {self.side!r}")
        if self.qty < 1:
            raise OrderRejected("qty must be >= 1")
        if self.side == "long" and not (self.stop < self.entry < self.target):
            raise OrderRejected("long bracket needs stop < entry < target")
        if self.side == "short" and not (self.target < self.entry < self.stop):
            raise OrderRejected("short bracket needs target < entry < stop")


def move_stop(b: Bracket, new_stop: float) -> Bracket:
    """Return a bracket with a tighter stop. Widening raises: "손절을 한 번이라도
    끌어내리면 계산 전체가 무너진다"."""
    widen = new_stop < b.stop if b.side == "long" else new_stop > b.stop
    if widen:
        raise OrderRejected(f"refusing to widen stop {b.stop} -> {new_stop}")
    return Bracket(b.side, b.qty, b.entry, new_stop, b.target)


def kill_switch(root: str = ".") -> bool:
    return os.path.exists(os.path.join(root, STOP_FILE))


def assert_live_allowed(mode: str, paper_report: str, env: dict[str, str] | None = None,
                        root: str = ".") -> None:
    """All of these must hold before any real order:
    1. config mode == "live"
    2. PABOT_LIVE_CONFIRM=I_ACCEPT_REAL_MONEY_RISK
    3. the P4 paper-trading report exists and says {"passed": true}
    4. no STOP file
    """
    env = dict(os.environ) if env is None else env
    problems = []
    if mode != "live":
        problems.append('config [general] mode is not "live"')
    if env.get(LIVE_CONFIRM_ENV) != LIVE_CONFIRM_VALUE:
        problems.append(f"{LIVE_CONFIRM_ENV} is not set to {LIVE_CONFIRM_VALUE}")
    try:
        with open(paper_report, encoding="utf-8") as f:
            if json.load(f).get("passed") is not True:
                problems.append("paper report did not pass")
    except (OSError, ValueError):
        problems.append(f"paper report missing or unreadable: {paper_report}")
    if kill_switch(root):
        problems.append("STOP file present")
    if problems:
        raise LiveNotAllowed("live trading refused: " + "; ".join(problems))
