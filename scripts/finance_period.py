"""Budget rate calculations shared by the growth and systems audits."""

from source_contract import WEEKS_PER_MONTH


def cash_runway_weeks(
    money: float,
    balance: float,
    *,
    source_aligned: bool,
    reported_weeks: float | None = None,
) -> float | None:
    """Return weeks before display rounding, using the source's budget period."""
    # The normalized source field is already rounded. Only legacy snapshots
    # can supply an independent runway estimate.
    if not source_aligned and reported_weeks is not None:
        return reported_weeks
    if balance < 0:
        cash = max(0.0, money)
        if source_aligned:
            # Scale the three-decimal conversion before dividing to keep an
            # exact integer cash/budget boundary on the correct side of <4/<8.
            scale = 1000
            return (cash * round(WEEKS_PER_MONTH * scale)) / (-balance * scale)
        return cash / -balance
    return None


def expense_ratio(expense: float, income: float) -> float | None:
    """Return the unrounded expense share when there is positive income."""
    return expense / income if income > 0 else None
