"""Train a LoRA adapter that routes bank support messages, then register it.

Runs as a Kubernetes Job on the GPU node (mlops/k8s/train-job.yaml), next to
vLLM on the time-sliced T4. The adapter is trained on the model vLLM already
serves, so vLLM can load it without a restart.

The new version gets the "staging" alias. vLLM's adapter-sync sidecar sees
that and serves it as "intent-staging". It is not promoted here: that is the
gate's job (lifecycle.py evaluate, then promote).
"""
import argparse
import hashlib
import json
import os
import random
import tempfile
import time

import mlflow
import torch
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

import common

LORA = {
    "r": 16,  # must be <= vLLM's --max-lora-rank
    "lora_alpha": 32,
    "lora_dropout": 0.05,
    # attention only: a small adapter (about 17 MB) that vLLM supports for Qwen2
    "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj"],
}


def encode(tok, text, label):
    """Token ids for one example, with the loss only on the answer."""
    msgs = common.messages(text)
    prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(
        msgs + [{"role": "assistant", "content": label}], tokenize=False
    )
    p_ids = tok(prompt, add_special_tokens=False).input_ids
    f_ids = tok(full, add_special_tokens=False).input_ids
    assert f_ids[: len(p_ids)] == p_ids, "chat template split the prompt differently"
    return f_ids, [-100] * len(p_ids) + f_ids[len(p_ids):]


def batches(examples, size, pad_id, rnd):
    order = list(range(len(examples)))
    rnd.shuffle(order)
    for i in range(0, len(order), size):
        chunk = [examples[j] for j in order[i : i + size]]
        width = max(len(ids) for ids, _ in chunk)
        ids = [x + [pad_id] * (width - len(x)) for x, _ in chunk]
        labels = [y + [-100] * (width - len(y)) for _, y in chunk]
        mask = [[1] * len(x) + [0] * (width - len(x)) for x, _ in chunk]
        yield torch.tensor(ids), torch.tensor(labels), torch.tensor(mask)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--seed", type=int, default=7)
    # fault injection for the demo: replace this share of labels with wrong ones
    ap.add_argument("--label-noise", type=float, default=0.0)
    # only for a local smoke test with a tiny model
    ap.add_argument("--base-model", default=common.BASE_MODEL)
    ap.add_argument("--base-revision", default=common.BASE_REVISION)
    ap.add_argument("--max-examples", type=int, default=0)
    args = ap.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    rnd = random.Random(args.seed)

    rows = common.load_jsonl("train.jsonl")
    with open(os.path.join(common.DATA_DIR, "train.jsonl"), "rb") as f:
        data_sha = hashlib.sha256(f.read()).hexdigest()
    
    if args.max_examples:
        rows = rows[: args.max_examples]
    
    if args.label_noise:
        for r in rows:
            if rnd.random() < args.label_noise:
                r["label"] = rnd.choice([x for x in common.LABELS if x != r["label"]])

    cuda = torch.cuda.is_available()
    device = "cuda" if cuda else "cpu"
    
    # the T4 has no bfloat16: fp16 base weights, fp32 adapter weights, autocast
    dtype = torch.float16 if cuda else torch.float32

    tok = AutoTokenizer.from_pretrained(args.base_model, revision=args.base_revision)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model, revision=args.base_revision, dtype=dtype
    ).to(device)
    model.config.use_cache = False
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(task_type="CAUSAL_LM", **LORA))

    examples = [encode(tok, r["text"], r["label"]) for r in rows]
    pad_id = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr)
    scaler = torch.amp.GradScaler("cuda", enabled=cuda)

    mlflow.set_experiment("banking-intent-train")
    
    with mlflow.start_run(run_name=f"lora r{LORA['r']} noise {args.label_noise}") as run:
        
        mlflow.log_params({
            "base_model": args.base_model,
            "base_revision": args.base_revision,
            "examples": len(examples),
            "epochs": args.epochs,
            "batch_size": args.batch_size,
            "lr": args.lr,
            "seed": args.seed,
            "label_noise": args.label_noise,
            "data_sha256": data_sha,
            "git_sha": os.environ.get("GIT_SHA", "local"),
            "gpu": torch.cuda.get_device_name(0) if cuda else "none",
            **{f"lora_{k}": v for k, v in LORA.items()},
        })

        model.train()
        step, start = 0, time.monotonic()
        
        for epoch in range(args.epochs):
            for ids, labels, mask in batches(examples, args.batch_size, pad_id, rnd):
                ids, labels, mask = ids.to(device), labels.to(device), mask.to(device)
                with torch.autocast(device, dtype=torch.float16, enabled=cuda):
                    loss = model(input_ids=ids, attention_mask=mask, labels=labels).loss
                scaler.scale(loss).backward()
                scaler.step(opt)
                scaler.update()
                opt.zero_grad(set_to_none=True)
                step += 1
                if step % 5 == 0:
                    mlflow.log_metric("train_loss", loss.item(), step=step)
                    print(f"epoch {epoch} step {step} loss {loss.item():.4f}", flush=True)
        
        mlflow.log_metric("train_loss", loss.item(), step=step)
        mlflow.log_metric("train_seconds", time.monotonic() - start)
        
        if cuda:
            mlflow.log_metric("gpu_peak_memory_gb", torch.cuda.max_memory_allocated() / 1e9)

        with tempfile.TemporaryDirectory() as tmp:
            model.save_pretrained(tmp)
            # lineage next to the weights, readable without MLflow
            with open(os.path.join(tmp, "train_info.json"), "w") as f:
                json.dump({"run_id": run.info.run_id, "data_sha256": data_sha,
                           "label_noise": args.label_noise, "labels": common.LABELS}, f)
            mlflow.log_artifacts(tmp, artifact_path="adapter")

        client = MlflowClient()
        try:
            client.create_registered_model(
                common.REGISTERED_MODEL,
                description="LoRA adapter on Qwen2.5-1.5B-Instruct that routes bank support messages",
            )
        except MlflowException as e:
            if e.error_code != "RESOURCE_ALREADY_EXISTS":
                raise
        version = client.create_model_version(
            common.REGISTERED_MODEL,
            source=f"{run.info.artifact_uri}/adapter",
            run_id=run.info.run_id,
            tags={"base_model": f"{args.base_model}@{args.base_revision}",
                  "data_sha256": data_sha, "label_noise": str(args.label_noise),
                  "gate": "pending"},
        )
        client.set_registered_model_alias(common.REGISTERED_MODEL, common.STAGING_ALIAS, version.version)

    print("---summary---")
    print(f"## Trained {common.REGISTERED_MODEL} version {version.version}\n")
    print("| | |\n|---|---|")
    print(f"| examples | {len(examples)} (label noise {args.label_noise}) |")
    print(f"| steps | {step} in {time.monotonic() - start:.0f} s |")
    print(f"| final loss | {loss.item():.4f} |")
    print(f"| alias | `{common.STAGING_ALIAS}`, served as `{common.SERVED_STAGING}` |")
    print(f"| MLflow run | `{run.info.run_id}` |")
    print("\nNext: run the workflow with `evaluate`.")


if __name__ == "__main__":
    main()