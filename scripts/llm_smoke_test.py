"""Exercise the configured extraction and judge models with synthetic input."""

import json
import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from signal_desk.ingest import Extractor
from signal_desk.llm import LLM, LLMUnavailable, redact_credentials
from signal_desk.schemas import JudgeDecisions
from signal_desk.store import Store


def main():
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    with TemporaryDirectory(prefix="signal-llm-smoke-") as directory:
        store = Store(Path(directory) / "smoke.sqlite3")
        llm = LLM(store)
        document = store.put_document("Synthetic smoke test", None, "TCS reported expansion of its advisory practice.")
        failed = False
        for role in ("extract", "judge"):
            print(f"{llm.provider}/{role} ({llm.models[role]})", flush=True)
            try:
                if role == "extract":
                    claims, _, _ = Extractor(llm).extract(document)
                    result = json.dumps([claim.model_dump(mode="json") for claim in claims], ensure_ascii=False)
                    print(redact_credentials(result, llm.key), flush=True)
                else:
                    result = llm.complete_json(
                        'Return one boolean in "allowed" for this synthetic verification record. '
                        'Allow it if its tier is 1, it has a supporting publisher, and hype_burst is false. '
                        '{"ticker":"TCS.NS","direction":"positive","event_kind":"other","tier":1,'
                        '"supporting_publishers":1,"hype_burst":false}',
                        JudgeDecisions, "judge",
                    )
                    if len(result.allowed) != 1:
                        raise ValueError("Judge returned the wrong number of decisions")
                    print(result.model_dump_json(), flush=True)
            except (LLMUnavailable, ValueError) as exc:
                print(redact_credentials(f"{role} failed: {exc}", llm.key), file=sys.stderr, flush=True)
                failed = True
        return int(failed)


if __name__ == "__main__":
    sys.exit(main())
