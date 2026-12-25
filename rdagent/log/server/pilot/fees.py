"""Per-fill fees shared by quoted trades, close fills and basket sizing."""

from pydantic import Field

from rdagent.log.server.team.plans import Contract


class FeeSchedule(Contract):
    # Existing accounts use fee_bps for both sides.
    fee_bps: float = Field(default=10, ge=0, le=100, allow_inf_nan=False)
    sell_fee_bps: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    min_fee: float = Field(default=0, ge=0, le=1000, allow_inf_nan=False)

    def fee_config(self) -> dict:
        return self.model_dump(include=set(FeeSchedule.model_fields))


def charge(config: dict, side: str, amount: float) -> float:
    """Apply the floor once per executed order."""
    if amount <= 0:
        return 0.0
    rate = config.get("sell_fee_bps") if side == "sell" else None
    if rate is None:
        rate = config["fee_bps"]
    return max(config.get("min_fee", 0), amount * rate / 10000)


def buying_power(config: dict, budget: float) -> float:
    """Largest gross purchase that leaves room for both fee constraints."""
    return max(0.0, min(budget / (1 + config["fee_bps"] / 10000), budget - config.get("min_fee", 0)))
