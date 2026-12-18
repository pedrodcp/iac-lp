"""Shared by train.py and lifecycle.py: names, labels and the prompt.

Module used for training and serving to build the prompt the same way.
"""
import json
import os
import re

# the model registry entry and the names vLLM serves the adapter under
REGISTERED_MODEL = "banking-intent"
PRODUCTION_ALIAS = "production"
STAGING_ALIAS = "staging"
SERVED_PRODUCTION = "intent"
SERVED_STAGING = "intent-staging"

# the base model vLLM already serves; the adapter is trained on top of it
BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
BASE_REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
BASE_SERVED = "qwen2.5-1.5b"

VLLM_URL = os.environ.get("VLLM_URL", "http://vllm.inference:8000")
DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))

LABELS = [
    "card_arrival",
    "lost_or_stolen_card",
    "exchange_rate",
    "transfer_not_received_by_recipient",
    "cash_withdrawal_charge",
    "pin_blocked",
    "top_up_failed",
    "request_refund",
    "change_pin",
    "declined_card_payment",
]

SYSTEM_PROMPT = (
    "You route customer messages for the support team of a bank. "
    "Reply with exactly one label from this list and nothing else:\n" + "\n".join(LABELS)
)


def messages(text):
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]


def to_label(answer):
    """The label in a model answer, or "invalid" when there is not exactly one."""
    text = answer.lower()
    exact = re.sub(r"[^a-z_]", "", text.strip().split("\n")[0])
    if exact in LABELS:
        return exact
    # check if the base model as wrapped the label in a sentence
    found = [label for label in LABELS if re.search(rf"(?<![a-z_]){label}(?![a-z_])", text)]
    return found[0] if len(found) == 1 else "invalid"


def load_jsonl(name):
    with open(os.path.join(DATA_DIR, name)) as f:
        return [json.loads(line) for line in f if line.strip()]