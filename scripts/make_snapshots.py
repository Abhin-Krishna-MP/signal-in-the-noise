"""Convert the documented stock CSV and index workbook to dated closing-price snapshots."""

import argparse
import csv
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signal_desk.market import BENCHMARK, UNIVERSE

STOCK_URL = "https://github.com/Anikadang/NIFTY50-Stock-Market-Analysis/blob/main/NIFTY50_all.csv"
INDEX_URL = "https://github.com/Mandeep2807/NIFTY50-ML-Prediction-EDA/blob/main/data/final%20dataset.xlsx"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stocks", type=Path)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/prices"))
    args = parser.parse_args()
    closes = {ticker: {} for ticker in [BENCHMARK, *UNIVERSE]}
    with args.stocks.open(newline="") as file:
        for row in csv.DictReader(file):
            ticker = row["Symbol"] + ".NS"
            if ticker in UNIVERSE and row["Series"] == "EQ" and row["Close"]:
                closes[ticker][row["Date"]] = float(row["Close"])
    with ZipFile(args.benchmark) as book:
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        for row in sheet.findall(".//{*}row")[1:]:
            cells = {cell.attrib["r"].rstrip("0123456789"): cell.findtext("{*}v") for cell in row}
            if cells.get("A") and cells.get("E"):
                day = date(1899, 12, 30) + timedelta(days=int(float(cells["A"])))
                closes[BENCHMARK][day.isoformat()] = float(cells["E"])
    cutoff = min(max(prices) for prices in closes.values())
    args.output.mkdir(parents=True, exist_ok=True)
    for ticker, prices in closes.items():
        recent = dict(sorted((day, value) for day, value in prices.items() if day <= cutoff)[-500:])
        source = INDEX_URL if ticker == BENCHMARK else STOCK_URL
        snapshot = {"as_of": max(recent), "url": source, "closes": recent}
        (args.output / f"{ticker}.json").write_text(json.dumps(snapshot, separators=(",", ":")) + "\n")
    print(f"Wrote {len(closes)} snapshots through {cutoff}")


if __name__ == "__main__":
    main()
