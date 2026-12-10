"""Publish the checked-in chart windows and model limits for the static UI."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

NAMES = {
    "RELIANCE": "Reliance Industries", "ONGC": "Oil and Natural Gas Corporation",
    "TCS": "Tata Consultancy Services", "INFY": "Infosys", "HCLTECH": "HCL Technologies",
    "HDFCBANK": "HDFC Bank", "ICICIBANK": "ICICI Bank", "AXISBANK": "Axis Bank",
    "ITC": "ITC", "HINDUNILVR": "Hindustan Unilever", "TATASTEEL": "Tata Steel",
    "JSWSTEEL": "JSW Steel", "SUNPHARMA": "Sun Pharmaceutical Industries",
    "CIPLA": "Cipla", "MARUTI": "Maruti Suzuki India",
}


def constant(file, name):
    module = ast.parse((ROOT / "signal_desk" / file).read_text())
    return next(ast.literal_eval(item.value) for item in module.body if isinstance(item, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name for target in item.targets))


def main():
    universe = constant("market.py", "UNIVERSE")
    benchmark = constant("market.py", "BENCHMARK")
    horizon = constant("quant.py", "HORIZON")
    app = ast.parse((ROOT / "signal_desk/app.py").read_text())
    market = ast.parse((ROOT / "signal_desk/market.py").read_text())
    target = next(item.value for item in ast.walk(app) if isinstance(item, ast.Assign)
                  and any(isinstance(left, ast.Name) and left.id == "target" for left in item.targets))
    bounds = next(item.value for item in ast.walk(app) if isinstance(item, ast.keyword)
                  and item.arg == "probability" and isinstance(item.value, ast.Call))
    stale_cutoff = next(item.value.right for item in ast.walk(app) if isinstance(item, ast.Assign)
                        and any(isinstance(left, ast.Name) and left.id == "oldest_fresh_date" for left in item.targets))
    drawdown = next(item for item in market.body if isinstance(item, ast.FunctionDef)
                    and item.name == "portfolio_reference")
    drawdown_slice = next(item for item in ast.walk(drawdown) if isinstance(item, ast.Slice))
    data = {
        "horizon": horizon, "benchmark": benchmark,
        "nudgeCap": ast.literal_eval(target.args[0]),
        "probabilityFloor": ast.literal_eval(bounds.args[1].args[0]),
        "probabilityCeiling": ast.literal_eval(bounds.args[0]),
        "staleDays": ast.literal_eval(stale_cutoff.keywords[0].value),
        "drawdownWindow": abs(ast.literal_eval(drawdown_slice.lower)),
        "stocks": {ticker: {"sector": sector, "company": NAMES[ticker.removesuffix(".NS")]}
                   for ticker, sector in universe.items()},
        "closes": {},
    }
    for ticker in [benchmark, *universe]:
        closes = json.loads((ROOT / "data/prices" / f"{ticker}.json").read_text())["closes"]
        data["closes"][ticker] = sorted(closes.items())[-(horizon + 1):]
    (ROOT / "signal_desk/static/market-view.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
