"""Thin OpenAI-compatible chat client (OpenAI, DeepSeek, Gemini, vLLM, Ollama, ...)."""

import json
import os
import re
import time

import yaml
from openai import OpenAI

SYSTEM = ("You are a senior security analyst in a Security Operations Center. You analyze network "
          "traffic that an upstream NIDS has already flagged as malicious and map it to MITRE ATT&CK "
          "tactics and techniques. Answer with a single valid JSON object and nothing else.")


def parse_json(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1])


class LLM:
    def __init__(self, provider, config_path="config.yaml"):
        cfg = yaml.safe_load(open(config_path))["providers"][provider]
        self.provider = provider
        self.model = cfg["model"]
        self.client = OpenAI(base_url=cfg.get("base_url"),
                             api_key=os.path.expandvars(str(cfg.get("api_key", ""))) or "none",
                             timeout=cfg.get("timeout", 600))
        self.temperature = cfg.get("temperature", 0)
        self.json_mode = cfg.get("json_mode", True)
        self.extra_body = cfg.get("extra_body") or {}

    @property
    def tag(self):
        return f"{self.provider}-{re.sub(r'[^A-Za-z0-9.]+', '_', self.model)}"

    def json(self, prompt, trace, stage, retries=3):
        """Send one prompt, parse the JSON answer, and append the exchange to `trace`."""
        for attempt in range(retries):
            try:
                r = self.client.chat.completions.create(
                    model=self.model, temperature=self.temperature,
                    messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                    response_format={"type": "json_object"} if self.json_mode else None,
                    extra_body=self.extra_body)
                text = r.choices[0].message.content or ""
                out = parse_json(text)
                trace.append({"stage": stage, "prompt": prompt, "response": text,
                              "tokens": r.usage.total_tokens if r.usage else None})
                return out
            except Exception as e:  # API or JSON errors: retry, then give up on this call
                print(f"  [{stage}] attempt {attempt + 1} failed: {type(e).__name__}: {str(e)[:200]}")
                time.sleep(2 * (attempt + 1))
        trace.append({"stage": stage, "prompt": prompt, "response": None, "tokens": None})
        return {}
