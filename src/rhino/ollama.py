"""Native Ollama client (`/api/chat`) for the benchmark: local server and Ollama Cloud.

It has the same `json(prompt, trace, stage)` interface as `llm.LLM`, so the pipeline code is reused
as is. Differences from the OpenAI-compatible client:
- it sets `num_ctx`, `think` and `num_predict`, which the `/v1` API cannot set;
- it records every attempt (answer, error, latency, input/output tokens) in the trace;
- it reads the Ollama Cloud API key from a .env file and sends it only to https://ollama.com.
"""

import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from .llm import SYSTEM, parse_json

CLOUD_URL = "https://ollama.com"

# Fixed retry policy: at most MAX_ATTEMPTS attempts per call. Before the next attempt, wait
# 30 s x attempt after HTTP 429 (cloud rate limit), 10 s x attempt after other API errors and
# no time after a malformed answer.
MAX_ATTEMPTS = 4


def read_key(env_file):
    """OLLAMA_API_KEY from a .env file. It is never printed, logged or put in os.environ."""
    for line in Path(env_file).read_text().splitlines():
        if line.strip().startswith("OLLAMA_API_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"")
    raise ValueError(f"no OLLAMA_API_KEY in {env_file}")


class OllamaLLM:
    def __init__(self, name, cfg, seed=0):
        self.name = name                      # deployment name, e.g. local-qwen3.8-27b
        self.url = cfg["url"].rstrip("/")
        self.model = cfg["model"]
        self.think = cfg.get("think", False)  # None: do not send the field
        self.options = {"temperature": 0, "seed": seed, **(cfg.get("options") or {})}
        self.timeout = cfg.get("timeout", 600)
        self._key = read_key(cfg["key_file"]) if cfg.get("key_file") else None
        if self._key and self.url != CLOUD_URL:
            raise ValueError("the API key is only sent to https://ollama.com")

    @property
    def tag(self):
        return self.name

    def settings(self):
        """Everything that changes the answers (recorded with each run, compared on resume)."""
        return {"url": self.url, "model": self.model, "think": self.think, "options": self.options,
                "system_prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
                "structured_output": False, "max_attempts": MAX_ATTEMPTS}

    def _post(self, path, body=None, timeout=None):
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
            return json.load(response)

    def identity(self):
        """Digest, quantization and context length, where the server exposes them."""
        out = {"model": self.model, "url": self.url}
        try:
            tags = self._post("/api/tags", timeout=60)["models"]
            entry = next((m for m in tags if m["name"] == self.model), None)
            if entry:
                out.update(digest=entry.get("digest"), size=entry.get("size"),
                           details=entry.get("details"))
        except (OSError, ValueError) as error:
            out["tags_error"] = f"{type(error).__name__}: {error}"
        try:
            show = self._post("/api/show", {"model": self.model}, timeout=60)
            info = show.get("model_info") or {}
            out["context_length"] = next((v for k, v in info.items()
                                          if k.endswith(".context_length")), None)
            out["show_details"] = show.get("details")
            out["capabilities"] = show.get("capabilities")
            out["parameters"] = show.get("parameters")
        except (OSError, ValueError) as error:
            out["show_error"] = f"{type(error).__name__}: {error}"
        return out

    def json(self, prompt, trace, stage):
        """Send one prompt and parse the JSON answer. Every attempt is appended to `trace`.
        Returns {} after MAX_ATTEMPTS failed attempts ("exhausted": true on the last entry)."""
        body = {"model": self.model, "stream": False, "options": self.options,
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": prompt}]}
        if self.think is not None:
            body["think"] = self.think
        for attempt in range(1, MAX_ATTEMPTS + 1):
            entry = {"stage": stage, "attempt": attempt, "prompt": prompt if attempt == 1 else None,
                     "start": time.time()}
            wait = 0
            try:
                r = self._post("/api/chat", body)
                message = r.get("message") or {}
                entry.update(response=message.get("content", ""), thinking=message.get("thinking"),
                             prompt_tokens=r.get("prompt_eval_count"),
                             output_tokens=r.get("eval_count"), done_reason=r.get("done_reason"),
                             server_duration_s=(r.get("total_duration") or 0) / 1e9)
                try:
                    out = parse_json(entry["response"])
                    if not isinstance(out, dict):
                        raise ValueError(f"answer is a {type(out).__name__}, not an object")
                    entry["status"] = "ok"
                except ValueError as error:  # json.JSONDecodeError is a ValueError
                    entry.update(status="malformed", error=f"{type(error).__name__}: {error}")
            except (OSError, ValueError) as error:  # HTTP errors, timeouts, bad server JSON
                code = getattr(error, "code", None)
                detail = ""
                if isinstance(error, urllib.error.HTTPError):
                    try:
                        detail = error.read().decode(errors="replace")[:300]
                    except OSError:
                        pass
                entry.update(status="api_error", http_status=code,
                             error=f"{type(error).__name__}: {error} {detail}".strip())
                wait = (30 if code == 429 else 10) * attempt
            entry["latency_s"] = time.time() - entry["start"]
            entry["tokens"] = (entry.get("prompt_tokens") or 0) + (entry.get("output_tokens") or 0)
            trace.append(entry)
            if entry["status"] == "ok":
                return out
            print(f"  [{self.name} {stage}] attempt {attempt} {entry['status']}: "
                  f"{entry['error'][:200]}", flush=True)
            if attempt == MAX_ATTEMPTS:
                entry["exhausted"] = True
                return {}
            time.sleep(wait)
