"""Build the small data files in mlops/ from the banking77 dataset.

Run once locally; the output is committed, so the cluster never downloads
data.

    python mlops/tools/make_data.py

banking77 (PolyAI, CC-BY-4.0): https://huggingface.co/datasets/PolyAI/banking77
"""
import json
import random
import re
import urllib.request
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq

# pinned dataset commit, so the files can be rebuilt exactly
REV = "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6"
URL = "https://huggingface.co/datasets/PolyAI/banking77/resolve/{rev}/{path}"

# the 10 intents the adapter learns (must match LABELS in common.py)
SEEN = [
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
# intents it never sees: they make up most of the "shifted" traffic
UNSEEN = [
    "apple_pay_or_google_pay",
    "age_limit",
    "terminate_account",
    "verify_my_identity",
    "edit_personal_details",
    "country_support",
    "lost_or_stolen_phone",
]

OUT = Path(__file__).resolve().parents[1]


def fetch(path):
    with urllib.request.urlopen(URL.format(rev=REV, path=path)) as r:
        return r.read()


def load(split, names):
    tmp = OUT / "tools" / f".{split}.parquet"
    tmp.write_bytes(fetch(f"data/{split}-00000-of-00001.parquet"))
    table = pq.read_table(tmp)
    tmp.unlink()
    rows = defaultdict(list)
    for text, label in zip(table.column("text").to_pylist(), table.column("label").to_pylist()):
        rows[names[label]].append(" ".join(text.split()))
    return rows


def write(name, rows):
    with open(OUT / name, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"{name}: {len(rows)} rows")


def main():
    card = fetch("README.md").decode()
    names = {int(i): n for i, n in re.findall(r"'(\d+)': (\S+)", card)}
    train, test = load("train", names), load("test", names)
    rnd = random.Random(77)

    train_rows, eval_rows, normal_rows, shifted_rows = [], [], [], []
    for label in SEEN:
        tr = rnd.sample(train[label], 40)
        te = rnd.sample(test[label], 33)  # test has 40 per intent: 20 + 10 + 3, no overlap
        train_rows += [{"text": t, "label": label} for t in tr]
        eval_rows += [{"text": t, "label": label} for t in te[:20]]
        normal_rows += [{"text": t, "label": label} for t in te[20:30]]
        shifted_rows += [{"text": t, "label": label} for t in te[30:33]]
    for label in UNSEEN:
        shifted_rows += [{"text": t, "label": label} for t in rnd.sample(test[label], 10)]

    for rows in (train_rows, eval_rows, normal_rows, shifted_rows):
        rnd.shuffle(rows)
    write("train.jsonl", train_rows)
    write("eval.jsonl", eval_rows)
    write("traffic_normal.jsonl", normal_rows)
    write("traffic_shifted.jsonl", shifted_rows)


if __name__ == "__main__":
    main()