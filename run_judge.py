"""Run the supplied simulator with the expanded dataset and a simulated clock."""

import argparse
from datetime import datetime, timedelta, timezone
import os

import judge_simulator as official

from dataset_tools import fixtures


class ExpandedDataset:
    def __init__(self):
        data = fixtures()
        self.categories = data["category"]
        self.merchants = data["merchant"]
        self.customers = data["customer"]
        self.triggers = data["trigger"]

    def load(self):
        return True


class SimulatedClient(official.BotClient):
    def __init__(self, url, start):
        super().__init__(url)
        self.now = start
        self.tick_count = 0

    def tick(self, triggers):
        now = self.now + timedelta(minutes=5 * self.tick_count)
        self.tick_count += 1
        return self._request("POST", "/v1/tick", 15, {
            "now": now.isoformat(), "available_triggers": triggers,
        })

    def reply(self, conv_id, merchant_id, message, turn):
        return self._request("POST", "/v1/reply", 15, {
            "conversation_id": conv_id, "merchant_id": merchant_id, "customer_id": None,
            "from_role": "merchant", "message": message,
            "received_at": (self.now + timedelta(minutes=5 * self.tick_count + turn)).isoformat(),
            "turn_number": turn,
        })


class ExpandedJudge(official.JudgeSimulator):
    def _warmup(self):
        if not super()._warmup():
            return False
        for scope, items in (("merchant", self.dataset.merchants), ("customer", self.dataset.customers)):
            for cid, payload in items.items():
                result, error, _ = self.client.push_context(scope, cid, 1, payload)
                if error or not result or not result.get("accepted"):
                    official.print_fail(f"Context push rejected for {scope}/{cid}")
                    return False
        health, error, _ = self.client.healthz()
        counts = (health or {}).get("contexts_loaded", {})
        return not error and all(counts.get(scope) == count for scope, count in
                                 (("category", 5), ("merchant", 50), ("customer", 200)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="full_evaluation",
                        choices=("full_evaluation", "phase2_short", "all", "warmup",
                                 "auto_reply_hell", "intent_transition", "hostile"))
    parser.add_argument("--url", default=os.getenv("BOT_URL", "http://127.0.0.1:3000"))
    parser.add_argument("--clock", type=datetime.fromisoformat,
                        default=datetime(2026, 4, 26, 9, tzinfo=timezone.utc))
    args = parser.parse_args()
    official.LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
    official.LLM_MODEL = os.getenv("LLM_MODEL", "")
    official.LLM_API_KEY = os.getenv("LLM_API_KEY", "")
    official.OLLAMA_URL = os.getenv("OLLAMA_URL", official.OLLAMA_URL)
    if official.LLM_PROVIDER != "ollama" and not official.LLM_API_KEY:
        parser.error("Set LLM_API_KEY and LLM_PROVIDER for the supplied simulator.")
    judge = ExpandedJudge(official.create_provider())
    judge.dataset = ExpandedDataset()
    judge.client = SimulatedClient(args.url, args.clock)
    official.BOT_URL = args.url
    raise SystemExit(0 if judge.run(args.scenario) else 1)


if __name__ == "__main__":
    main()
