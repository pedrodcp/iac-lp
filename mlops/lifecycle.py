"""Gate, promotion, rollback and drift check for the banking-intent adapter.

evaluate  send the eval set to the staging adapter and to production (or the
          base model, before the first promotion); pass only if staging is
          no worse. Before the first promotion latency has a fixed ceiling,
          since an adapter is always slower than the bare base model.
          Tags the version gate=passed or gate=failed.
          
promote   move the "production" alias to the staging version, only if it
          passed the gate. vLLM's sidecar then serves it as "intent".

rollback  move "production" back to the version it replaced.

drift     replay a traffic file through production and compare it with the
          eval set: input length, words never seen in training, and the
          spread of predicted labels. Fails when traffic has drifted.

Every command exits 1 when it refuses or fails, so the workflow goes red.
"""
import argparse
import json
import math
import os
import re
import sys
import time

import requests
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

import common

# gate: staging must reach this accuracy, and lose at most MAX_DROP against
# what it replaces (4 prompts in 200: temperature 0 is not fully deterministic)
MIN_ACCURACY = 0.80
MAX_DROP = 0.02
MAX_P95_RATIO = 1.5
# against the base model a ratio is unfair: on the T4 any LoRA adapter makes
# each request ~2.4x slower, however well it is trained. Until the first
# promotion, staging has to stay under this p95 instead
MAX_P95_FIRST_S = 0.5
# drift: PSI above 0.2 is the usual "significant shift" rule of thumb
PSI_LIMIT = 0.2
UNSEEN_WORDS_RATIO = 2.0

client = MlflowClient()  # reads MLFLOW_TRACKING_URI


def alias(name):
    try:
        return client.get_model_version_by_alias(common.REGISTERED_MODEL, name)
    except MlflowException:
        return None


def adapter_path(version):
    # where the adapter-sync sidecar puts each version inside the vLLM pod
    return f"{os.environ.get('ADAPTER_DIR', '/adapters')}/v{version.version}"


def wait_served(served, version, timeout=180):
    """Wait until vLLM serves `served` from this version's files."""
    want = adapter_path(version)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            models = requests.get(f"{common.VLLM_URL}/v1/models", timeout=10).json()["data"]
            if any(m["id"] == served and m.get("root") == want for m in models):
                return
        except requests.RequestException:
            pass
        time.sleep(5)
    sys.exit(f"vLLM does not serve {served} from {want} after {timeout} s. "
             "Check the adapter-sync container: kubectl -n inference logs deploy/vllm -c adapter-sync")


def predict(model, texts):
    out = []
    for text in texts:
        start = time.monotonic()
        r = requests.post(
            f"{common.VLLM_URL}/v1/chat/completions",
            json={"model": model, "messages": common.messages(text),
                  "temperature": 0, "max_tokens": 16},
            timeout=60,
        )
        r.raise_for_status()
        answer = r.json()["choices"][0]["message"]["content"]
        out.append({"text": text, "answer": answer, "label": common.to_label(answer),
                    "seconds": round(time.monotonic() - start, 3)})
    return out


def p95(values):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))]


def score(rows, preds):
    correct = sum(p["label"] == r["label"] for r, p in zip(rows, preds))
    return {
        "accuracy": correct / len(rows),
        "invalid_rate": sum(p["label"] == "invalid" for p in preds) / len(preds),
        "p95_s": p95([p["seconds"] for p in preds]),
    }


def start_run(experiment, name):
    exp = client.get_experiment_by_name(experiment)
    exp_id = exp.experiment_id if exp else client.create_experiment(experiment)
    return client.create_run(exp_id, tags={"mlflow.runName": name}).info.run_id


def summary(title, rows):
    print("---summary---")
    print(f"## {title}\n")
    for line in rows:
        print(line)


def evaluate():
    staging = alias(common.STAGING_ALIAS)
    if staging is None:
        sys.exit("No staging version. Run the workflow with train first.")
    production = alias(common.PRODUCTION_ALIAS)
    # before the first promotion the adapter has to beat the plain base model
    against = common.SERVED_PRODUCTION if production else common.BASE_SERVED
    against_desc = f"version {production.version}" if production else "base model"

    wait_served(common.SERVED_STAGING, staging)
    if production:
        wait_served(common.SERVED_PRODUCTION, production)

    rows = common.load_jsonl("eval.jsonl")
    texts = [r["text"] for r in rows]
    s_preds, c_preds = predict(common.SERVED_STAGING, texts), predict(against, texts)
    s, c = score(rows, s_preds), score(rows, c_preds)

    if production:
        latency_check = (f"p95 latency at most {MAX_P95_RATIO}x {against_desc}",
                         s["p95_s"] <= c["p95_s"] * MAX_P95_RATIO)
    else:
        latency_check = (f"p95 latency at most {MAX_P95_FIRST_S} s (first promotion)",
                         s["p95_s"] <= MAX_P95_FIRST_S)
    checks = {
        f"accuracy at least {MIN_ACCURACY:.2f}": s["accuracy"] >= MIN_ACCURACY,
        f"accuracy no more than {MAX_DROP:.2f} below {against_desc}": s["accuracy"] >= c["accuracy"] - MAX_DROP,
        latency_check[0]: latency_check[1],
    }
    passed = all(checks.values())

    rid = start_run("banking-intent-gate", f"gate v{staging.version} vs {against_desc}")
    client.log_param(rid, "staging_version", staging.version)
    client.log_param(rid, "compared_with", against_desc)
    client.log_param(rid, "eval_rows", len(rows))
    for k, v in s.items():
        client.log_metric(rid, f"staging_{k}", v)
    for k, v in c.items():
        client.log_metric(rid, f"compared_{k}", v)
    client.log_metric(rid, "passed", int(passed))
    client.log_dict(rid, {"staging": s_preds, "compared": c_preds}, "predictions.json")
    client.set_terminated(rid)

    name, ver = common.REGISTERED_MODEL, staging.version
    client.set_model_version_tag(name, ver, "gate", "passed" if passed else "failed")
    client.set_model_version_tag(name, ver, "gate_accuracy", f"{s['accuracy']:.4f}")
    client.set_model_version_tag(name, ver, "gate_run_id", rid)

    summary(f"Gate for {name} version {ver}: {'PASSED' if passed else 'FAILED'}", [
        f"| | staging v{ver} | {against_desc} |", "|---|---|---|",
        f"| accuracy | {s['accuracy']:.3f} | {c['accuracy']:.3f} |",
        f"| invalid answers | {s['invalid_rate']:.3f} | {c['invalid_rate']:.3f} |",
        f"| p95 latency (s) | {s['p95_s']:.3f} | {c['p95_s']:.3f} |",
        "", *[f"- {'ok' if ok else 'FAILED'}: {k}" for k, ok in checks.items()],
        "", "Next: `promote`." if passed else "Not promotable. Train again.",
    ])
    return 0 if passed else 1


def set_production(version, previous):
    name = common.REGISTERED_MODEL
    client.set_registered_model_alias(name, common.PRODUCTION_ALIAS, version.version)
    if previous is not None:
        client.set_registered_model_tag(name, "previous_production", previous.version)
    client.set_model_version_tag(name, version.version, "promoted_at",
                                 time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    wait_served(common.SERVED_PRODUCTION, version)


def promote():
    staging = alias(common.STAGING_ALIAS)
    if staging is None:
        sys.exit("No staging version to promote.")
    gate = staging.tags.get("gate")
    if gate != "passed":
        sys.exit(f"Version {staging.version} has gate={gate}. Only a version that passed "
                 "evaluate can be promoted.")
    previous = alias(common.PRODUCTION_ALIAS)
    set_production(staging, previous)
    client.delete_registered_model_alias(common.REGISTERED_MODEL, common.STAGING_ALIAS)
    replaced = (f"- It replaced version {previous.version}. `rollback` goes back to it."
                if previous else "- It is the first production version, so there is nothing to roll back to yet.")
    summary(f"Promoted {common.REGISTERED_MODEL} version {staging.version}", [
        f"- `production` now points at version {staging.version} "
        f"(gate accuracy {staging.tags.get('gate_accuracy')}), served as `{common.SERVED_PRODUCTION}`.",
        replaced,
    ])
    return 0


def rollback():
    name = common.REGISTERED_MODEL
    current = alias(common.PRODUCTION_ALIAS)
    prev = client.get_registered_model(name).tags.get("previous_production")
    if current is None or prev is None:
        sys.exit("Nothing to roll back: no production version, or no version before it.")
    target = client.get_model_version(name, prev)
    if target.tags.get("gate") != "passed":
        sys.exit(f"Version {prev} never passed the gate. Refusing to serve it.")
    set_production(target, current)
    summary(f"Rolled back {name} to version {prev}", [
        f"- `production` moved from version {current.version} to {prev}.",
        f"- Running `rollback` again goes forward to version {current.version}.",
    ])
    return 0


def psi(ref_counts, cur_counts):
    """Population stability index, with +0.5 smoothing so empty bins stay finite."""
    keys = set(ref_counts) | set(cur_counts)
    rt = sum(ref_counts.values()) + 0.5 * len(keys)
    ct = sum(cur_counts.values()) + 0.5 * len(keys)
    total = 0.0
    for k in keys:
        r = (ref_counts.get(k, 0) + 0.5) / rt
        c = (cur_counts.get(k, 0) + 0.5) / ct
        total += (c - r) * math.log(c / r)
    return total


def words(text):
    return re.findall(r"[a-z']+", text.lower())


def length_bins(texts, edges):
    counts = {i: 0 for i in range(len(edges) + 1)}
    for t in texts:
        n = len(words(t))
        counts[sum(n > e for e in edges)] += 1
    return counts


def unseen_rate(texts, vocab):
    toks = [w for t in texts for w in words(t)]
    return sum(w not in vocab for w in toks) / max(1, len(toks))


def drift(traffic):
    production = alias(common.PRODUCTION_ALIAS)
    if production is None:
        sys.exit("No production version yet: promote one first.")
    wait_served(common.SERVED_PRODUCTION, production)

    vocab = {w for r in common.load_jsonl("train.jsonl") for w in words(r["text"])}
    ref = [r["text"] for r in common.load_jsonl("eval.jsonl")]
    cur = [r["text"] for r in common.load_jsonl(f"traffic_{traffic}.jsonl")]

    # input drift, no model needed
    lens = sorted(len(words(t)) for t in ref)
    edges = sorted({lens[int(len(lens) * q)] for q in (0.2, 0.4, 0.6, 0.8)})
    length_psi = psi(length_bins(ref, edges), length_bins(cur, edges))
    ref_unseen, cur_unseen = unseen_rate(ref, vocab), unseen_rate(cur, vocab)

    # prediction drift: no labels needed, which is the point in production
    ref_p = predict(common.SERVED_PRODUCTION, ref)
    cur_p = predict(common.SERVED_PRODUCTION, cur)
    count = lambda preds: {l: sum(p["label"] == l for p in preds) for l in common.LABELS + ["invalid"]}
    pred_psi = psi(count(ref_p), count(cur_p))

    checks = {
        f"predicted-label PSI at most {PSI_LIMIT}": pred_psi <= PSI_LIMIT,
        f"input-length PSI at most {PSI_LIMIT}": length_psi <= PSI_LIMIT,
        f"unseen-word rate at most {UNSEEN_WORDS_RATIO}x the eval set": cur_unseen <= ref_unseen * UNSEEN_WORDS_RATIO,
    }
    drifted = not all(checks.values())

    rid = start_run("banking-intent-drift", f"drift {traffic} on v{production.version}")
    client.log_param(rid, "production_version", production.version)
    client.log_param(rid, "traffic", traffic)
    for k, v in {"predicted_label_psi": pred_psi, "input_length_psi": length_psi,
                 "unseen_word_rate": cur_unseen, "reference_unseen_word_rate": ref_unseen,
                 "drifted": int(drifted)}.items():
        client.log_metric(rid, k, v)
    client.log_dict(rid, {"reference": count(ref_p), "current": count(cur_p)}, "label_counts.json")
    client.set_terminated(rid)

    top = sorted(count(cur_p).items(), key=lambda kv: -kv[1])[:3]
    summary(f"Drift check, `{traffic}` traffic on version {production.version}: "
            f"{'DRIFT' if drifted else 'no drift'}", [
        "| | eval set | traffic |", "|---|---|---|",
        f"| predicted-label PSI | | {pred_psi:.3f} |",
        f"| input-length PSI | | {length_psi:.3f} |",
        f"| unseen-word rate | {ref_unseen:.3f} | {cur_unseen:.3f} |",
        f"| top predicted labels | | {', '.join(f'{l} ({n})' for l, n in top)} |",
        "", *[f"- {'ok' if ok else 'DRIFT'}: {k}" for k, ok in checks.items()],
        "", "Next: look at the traffic, label some of it, retrain." if drifted else "",
    ])
    return 1 if drifted else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["evaluate", "promote", "rollback", "drift"])
    ap.add_argument("--traffic", choices=["normal", "shifted"], default="normal")
    args = ap.parse_args()
    if args.action == "drift":
        return drift(args.traffic)
    return {"evaluate": evaluate, "promote": promote, "rollback": rollback}[args.action]()


if __name__ == "__main__":
    sys.exit(main())