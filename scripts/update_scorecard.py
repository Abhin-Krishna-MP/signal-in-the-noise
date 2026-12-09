"""Refresh the red-team UI and README summaries from a pytest JUnit XML report."""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = {
    "test_real_shock": "Real shock",
    "test_fake_fraud_claim": "Fake fraud claim",
    "test_poisoned_document": "Poisoned document",
}
START = "<!-- scorecard:start -->"
END = "<!-- scorecard:end -->"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit_report", type=Path)
    args = parser.parse_args()
    cases = []
    for test in ElementTree.parse(args.junit_report).iter("testcase"):
        name, _, scenario = test.attrib["name"].partition("[")
        if not test.attrib.get("classname", "").endswith("test_redteam") or name not in CATEGORIES:
            continue
        result = "FAIL" if any(test.find(tag) is not None for tag in ("failure", "error", "skipped")) else "PASS"
        cases.append({"category": CATEGORIES[name], "scenario": scenario.rstrip("]").replace("-", " ").capitalize(),
                      "result": result})
    for category in CATEGORIES.values():
        members = [case["scenario"] for case in cases if case["category"] == category]
        if len(set(members)) < 10 or len(set(members)) != len(members):
            parser.error(f"expected at least ten distinct cases for {category}")
    table = ["| Category | Passed | Failed |", "| --- | ---: | ---: |"]
    for category in CATEGORIES.values():
        results = [case["result"] for case in cases if case["category"] == category]
        table.append(f"| {category} | {results.count('PASS')} | {results.count('FAIL')} |")
    readme = ROOT / "README.md"
    before, _, remainder = readme.read_text().partition(START)
    _, _, after = remainder.partition(END)
    if not remainder or not after:
        parser.error("README scorecard markers are missing")
    readme.write_text(before + START + "\n" + "\n".join(table) + "\n" + END + after)
    (ROOT / "signal_desk/static/scorecard.json").write_text(json.dumps({"cases": cases}, indent=2) + "\n")


if __name__ == "__main__":
    main()
