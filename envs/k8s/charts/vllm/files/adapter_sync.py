"""Keep vLLM's LoRA adapters in step with the MLflow registry aliases.

Runs as a sidecar in the vLLM pod. Every few seconds it compares what each
alias points at with what vLLM actually serves (GET /v1/models), and fixes
any difference.
"""

import json
import os
import shutil
import time
import urllib.request

import mlflow
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

VLLM = os.environ.get("VLLM_URL", "http://localhost:8000")
ROOT = os.environ.get("ADAPTER_DIR", "/adapters")
MODEL = os.environ["REGISTERED_MODEL"]
INTERVAL = int(os.environ.get("SYNC_INTERVAL_SECONDS", "15"))

PAIRS = dict(p.split("=", 1) for p in os.environ["ADAPTERS"].split(","))

client = MlflowClient()


def vllm(method, path, body=None):
    req = urllib.request.Request(
        VLLM + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode()


def version_for(alias):
    try:
        return client.get_model_version_by_alias(MODEL, alias)
    except MlflowException:
        return None  # no registered model yet, or the alias is not set


def fetch(version):
    path = os.path.join(ROOT, f"v{version.version}")

    if not os.path.exists(os.path.join(path, "adapter_config.json")):
        tmp = path + ".tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        local = mlflow.artifacts.download_artifacts(artifact_uri=version.source, dst_path=tmp)
        shutil.rmtree(path, ignore_errors=True)
        os.rename(local, path)
        shutil.rmtree(tmp, ignore_errors=True)

    return path


def reconcile():
    served = {m["id"]: m.get("root") for m in json.loads(vllm("GET", "/v1/models"))["data"] if m.get("parent")}  # adapters have a parent, the base model don't
    
    for name, alias in PAIRS.items():
        version = version_for(alias)

        if version is None:
            if name in served:
                vllm("POST", "/v1/unload_lora_adapter", {"lora_name": name})
                print(f"unloaded {name}: alias {alias} is not set", flush=True)
            continue
        
        path = fetch(version)
        
        if served.get(name) != path:
            # a new path per version, so vLLM's never mixes the old weights
            vllm("POST", "/v1/load_lora_adapter",
                 {"lora_name": name, "lora_path": path, "load_inplace": name in served})
            print(f"{name} -> {MODEL} version {version.version} ({alias})", flush=True)


def main():
    os.makedirs(ROOT, exist_ok=True)
    
    while True:
        try:
            reconcile()
        except Exception as e:
            print(f"sync skipped: {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()