"""Load the provided expanded dataset and write the canonical submission."""

import argparse
import json
from pathlib import Path

from bot import compose


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "dataset" / "expanded"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fixtures():
    return {
        kind: {path.stem: read(path) for path in sorted((DATA / folder).glob("*.json"))}
        for kind, folder in (("category", "categories"), ("merchant", "merchants"),
                             ("customer", "customers"), ("trigger", "triggers"))
    }


def pairs():
    return read(DATA / "test_pairs.json")["pairs"]


def contexts(data, pair):
    merchant = data["merchant"][pair["merchant_id"]]
    return (data["category"][merchant["category_slug"]], merchant, data["trigger"][pair["trigger_id"]],
            data["customer"].get(pair.get("customer_id")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "submission.jsonl")
    args = parser.parse_args()
    data = fixtures()
    rows = [dict(test_id=entry["test_id"], **compose(*contexts(data, entry))) for entry in pairs()]
    assert len(rows) == 30 and len({row["test_id"] for row in rows}) == 30
    args.out.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    print(f"Wrote {len(rows)} canonical drafts to {args.out}")


if __name__ == "__main__":
    main()
