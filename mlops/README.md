# mlops

The model lifecycle for the GPU demo: train a LoRA adapter, register it in MLflow, gate it, promote it from `staging` to `production`, and check for drift. vLLM serves it. The [MLOps section of the main README](../README.md#mlops-loop) explains each step, with results.

| File | What it is |
|------|------------|
| `common.py` | Names, labels and the prompt, shared by training and serving |
| `train.py` | Fine-tunes the adapter on the T4 and registers it with the `staging` alias |
| `lifecycle.py` | `evaluate` (the gate), `promote`, `rollback`, `drift` |
| `train.jsonl` | 400 messages, 40 for each of 10 intents |
| `eval.jsonl` | 200 held-out messages for the gate |
| `traffic_normal.jsonl` | 100 more held-out messages from the same 10 intents |
| `traffic_shifted.jsonl` | 100 messages, 70 of them from 7 intents the model never saw |
| `k8s/` | Job templates the `MLOps` workflow fills in |
| `tools/make_data.py` | Rebuilds the four data files from the dataset |

The workflow loads every file at the top level of this folder into a ConfigMap, so keep that level small and text only.

## Data

The data files are a subset of [banking77](https://huggingface.co/datasets/PolyAI/banking77) by PolyAI (Casanueva et al., 2020, "Efficient Intent Detection with Dual Sentence Encoders"), licensed [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/). `tools/make_data.py` picks them from the dataset at a pinned commit and only collapses extra spaces in the text.