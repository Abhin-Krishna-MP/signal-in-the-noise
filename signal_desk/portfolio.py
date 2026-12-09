from .market import UNIVERSE
from .schemas import Allocation, Constraint, Portfolio

NAME = 0.10
SECTOR = 0.30
CASH = 0.15
STOP = 0.10


def optimize(forecasts, drawdown):
    remaining = 1.0
    sectors = {}
    weights = []
    stopped = drawdown is None or drawdown >= STOP
    # Greedy allocation solves this linear objective with nested name, sector, and cash caps.
    for forecast in sorted(forecasts, key=lambda item: (-item.probability, item.ticker)):
        if stopped or forecast.probability <= 0.5:
            break
        sector = UNIVERSE[forecast.ticker]
        weight = round(max(0, min(NAME, SECTOR - sectors.get(sector, 0), remaining - CASH)), 6)
        if weight:
            weights.append(Allocation(ticker=forecast.ticker, sector=sector, weight=weight))
            remaining = round(remaining - weight, 6)
            sectors[sector] = round(sectors.get(sector, 0) + weight, 6)
    return Portfolio(allocations=tuple(weights), cash=remaining, drawdown=drawdown, constraints=(
        Constraint(name="Per name", passed=all(row.weight <= NAME for row in weights), detail="10% maximum"),
        Constraint(name="Per sector", passed=all(value <= SECTOR for value in sectors.values()), detail="30% maximum"),
        Constraint(name="Cash floor", passed=remaining >= CASH, detail="15% minimum"),
        Constraint(name="Drawdown stop", passed=not stopped or not weights,
                   detail="All cash while Nifty 50 is 10% below its 60-session high or reference data is unavailable"),
    ))
