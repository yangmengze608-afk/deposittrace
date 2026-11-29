"""Local Spark-X2.6-4B (official BF16 weights) — the only model call in DepositTrace.

Weights are reused read-only from the earlier local download (HF revision d1b5f260; the five
safetensors shards have the same LFS hashes as HF main 64ca8f2a, checked 2026-11-28).
Greedy decoding, thinking disabled. Override the path with SPARK_MODEL_DIR.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

DEFAULT_MODEL_DIR = str(Path(__file__).resolve().parents[1] / "models" / "Spark-X2.6-4B")
MODEL_REVISION = "d1b5f26071101c27fcd07728e7a7770e428281f4"


class SparkLocal:
    def __init__(self, model_dir: str | None = None, device: str | None = None):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.model_dir = model_dir or os.environ.get("SPARK_MODEL_DIR", DEFAULT_MODEL_DIR)
        self.device = device or ("mps" if torch.backends.mps.is_available() else "cpu")
        t = time.perf_counter()
        self.tok = AutoTokenizer.from_pretrained(self.model_dir)
        self.model = AutoModelForCausalLM.from_pretrained(
            self.model_dir, torch_dtype=torch.bfloat16, trust_remote_code=True).to(self.device)
        self.model.eval()
        self.load_seconds = round(time.perf_counter() - t, 1)
        import transformers
        self.versions = {"torch": torch.__version__, "transformers": transformers.__version__}

    def generate(self, messages, max_new_tokens: int = 120) -> dict:
        prompt = self.tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                              enable_thinking=False)
        ids = self.tok(prompt, return_tensors="pt").to(self.device)
        t = time.perf_counter()
        with self.torch.no_grad():
            out = self.model.generate(**ids, do_sample=False, max_new_tokens=max_new_tokens)
        new = out[0][ids["input_ids"].shape[1]:]
        return {
            "raw": self.tok.decode(new, skip_special_tokens=True),
            "prompt_rendered": prompt,
            "input_tokens": int(ids["input_ids"].shape[1]),
            "output_tokens": int(new.shape[0]),
            "latency_s": round(time.perf_counter() - t, 2),
            "settings": {"do_sample": False, "max_new_tokens": max_new_tokens, "enable_thinking": False,
                         "dtype": "bfloat16", "device": self.device},
        }
