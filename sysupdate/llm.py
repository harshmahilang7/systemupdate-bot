"""One client for all model calls.

- Groq is the default for everything (several keys, rotated automatically).
- Claude can write the article when WRITER=claude and ANTHROPIC_API_KEY is set.
- Rate limits are handled by honouring the provider's retry-after header; there are no fixed waits.
"""

import json
import re
import time

from . import log

_UNICODE_FIXES = str.maketrans({
    "‑": "-", "‐": "-", " ": " ", " ": " ", " ": " ",
    " ": " ", "​": "", "‌": "", "‍": "", "﻿": "",
})


def clean_text(text: str) -> str:
    """Normalise invisible and non-breaking characters that models like to emit."""
    return text.translate(_UNICODE_FIXES) if text else text


def parse_json(text: str):
    """Parse a JSON object/array from a model reply, tolerating code fences or extra prose."""
    if not text:
        raise ValueError("empty model reply")
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i != -1]
    if not starts:
        raise ValueError("no JSON found in model reply")
    start = min(starts)
    end = max(t.rfind("}"), t.rfind("]"))
    return json.loads(t[start:end + 1])


class LLMError(Exception):
    pass


class DailyLimit(LLMError):
    """Every key has used its free daily allowance for this model; retrying today is pointless."""


class LLM:
    MAX_ATTEMPTS = 6

    def __init__(self, cfg):
        self.cfg = cfg
        self.log = log.get()
        self._key_index = 0
        self.calls = 0
        self.tokens = 0
        self._day_out = {}          # model -> keys that hit their daily limit in this run

    # ------------------------------------------------------------------ public

    def complete(self, system: str, user: str, *, max_tokens: int = 1500,
                 temperature: float = 0.4, json_mode: bool = False, role: str = "research",
                 model: str = None) -> str:
        """Return the model's text reply. role='writer' / 'critic' use Claude when configured."""
        if role == "writer" and self.cfg.writer == "claude":
            # thinking shares the output budget, so leave headroom; length comes from the prompt
            text = self._claude(system, user, max(max_tokens * 3, 8000), model=self.cfg.claude_model)
        elif role == "critic" and self.cfg.critic == "claude":
            text = self._claude(system, user, max(max_tokens, 16000), model=self.cfg.critic_model, effort="high")
        else:
            if role == "light" and not model:
                # reading sources, screening headlines, planning: the smaller model has its own quota
                model = self.cfg.groq_light_model or None
            text = self._groq(system, user, max_tokens, temperature, json_mode, model=model,
                              fallback=self.cfg.groq_model if role == "light" else None)
        return clean_text(text)

    def json(self, system: str, user: str, *, max_tokens: int = 1500,
             temperature: float = 0.2, role: str = "research", model: str = None):
        """Return parsed JSON. Retries once with a stricter instruction if parsing fails."""
        reply = self.complete(system, user, max_tokens=max_tokens, temperature=temperature,
                              json_mode=True, role=role, model=model)
        try:
            return parse_json(reply)
        except (ValueError, json.JSONDecodeError):
            reply = self.complete(system + "\nReply with valid JSON only. No prose, no code fences.",
                                  user, max_tokens=max_tokens, temperature=0.0,
                                  json_mode=True, role=role, model=model)
            return parse_json(reply)

    def vision_json(self, prompt: str, image_path: str, *, max_tokens: int = 700) -> dict:
        """Ask a Groq vision model about one image; returns parsed JSON. Raises LLMError if unavailable."""
        import base64
        import io
        from groq import Groq
        import groq
        from PIL import Image

        with Image.open(image_path) as im:
            im = im.convert("RGB")
            im.thumbnail((1280, 1280))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                 {"type": "image_url", "image_url": {"url": url}}]}]
        last = None
        for attempt in range(len(self.cfg.groq_keys) * 2 or 1):
            key = self.cfg.groq_keys[self._key_index % len(self.cfg.groq_keys)]
            try:
                resp = Groq(api_key=key, max_retries=0).chat.completions.create(
                    model=self.cfg.vision_model, messages=messages, temperature=0.0,
                    max_completion_tokens=max_tokens, response_format={"type": "json_object"})
                self.calls += 1
                return parse_json(resp.choices[0].message.content or "")
            except groq.RateLimitError as e:
                last = "rate limit"
                self._key_index += 1
                if (attempt + 1) % len(self.cfg.groq_keys) == 0:
                    time.sleep(_retry_after(e, default=15))
            except groq.APIStatusError as e:
                raise LLMError(f"vision model HTTP {e.status_code}: {str(e)[:150]}") from e
            except (groq.APIConnectionError, ValueError, json.JSONDecodeError) as e:
                last = str(e)[:150]
                self._key_index += 1
        raise LLMError(f"vision check failed ({last})")

    # ------------------------------------------------------------------ groq

    def _groq(self, system, user, max_tokens, temperature, json_mode, model=None, fallback=None):
        model = model or self.cfg.groq_model
        keys = self.cfg.groq_keys
        if not keys:
            raise LLMError("No Groq API keys configured (GROQ_API_KEYS).")
        if len(self._day_out.get(model, ())) >= len(keys):
            if fallback and fallback != model:
                return self._groq(system, user, max_tokens, temperature, json_mode, model=fallback)
            raise DailyLimit(f"Groq daily limit reached for {model} on all {len(keys)} key(s)")
        try:
            return self._groq_once(system, user, max_tokens, temperature, json_mode, model)
        except DailyLimit:
            if fallback and fallback != model:
                self.log.info(f"    {model} daily limit reached; using {fallback}")
                return self._groq(system, user, max_tokens, temperature, json_mode, model=fallback)
            raise

    def _groq_once(self, system, user, max_tokens, temperature, json_mode, model):
        from groq import Groq
        import groq

        keys = self.cfg.groq_keys
        out = self._day_out.setdefault(model, set())

        extra = {}
        if model.startswith("openai/gpt-oss"):
            extra["reasoning_effort"] = "low"
        if json_mode:
            extra["response_format"] = {"type": "json_object"}

        last_error = None
        for attempt in range(self.MAX_ATTEMPTS):
            if len(out) >= len(keys):
                raise DailyLimit(f"Groq daily limit reached for {model} on all {len(keys)} key(s)")
            while keys[self._key_index % len(keys)] in out:
                self._key_index += 1
            key = keys[self._key_index % len(keys)]
            try:
                resp = Groq(api_key=key, max_retries=0).chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                    temperature=temperature,
                    max_completion_tokens=max_tokens,
                    **extra,
                )
                self.calls += 1
                if getattr(resp, "usage", None):
                    self.tokens += resp.usage.total_tokens or 0
                text = resp.choices[0].message.content or ""
                if text.strip():
                    return text
                last_error = "empty reply"
                max_tokens = int(max_tokens * 1.5)  # reasoning may have used the budget
            except groq.RateLimitError as e:
                last_error = "rate limit"
                if _is_daily(e):                 # per-day cap: this key is done for today, don't wait
                    out.add(key)
                    self.log.info(f"    Groq key {keys.index(key) + 1}: daily limit for {model} reached")
                    self._key_index += 1
                    continue
                self._key_index += 1
                if (attempt + 1) % len(keys) == 0:  # every key is limited: wait as told
                    wait = _retry_after(e, default=20)
                    self.log.info(f"    Groq rate limit on all keys, waiting {wait}s as requested by Groq")
                    time.sleep(wait)
            except groq.APIStatusError as e:
                last_error = f"HTTP {e.status_code}: {str(e)[:120]}"
                if e.status_code == 413:      # request larger than the per-minute budget
                    self._key_index += 1
                    max_tokens = max(600, int(max_tokens * 0.7))
                    if (attempt + 1) % len(keys) == 0:
                        wait = _retry_after(e, default=30)
                        self.log.info(f"    Groq token budget full, waiting {wait}s as requested")
                        time.sleep(wait)
                elif e.status_code == 400 and json_mode and "json" in str(e).lower():
                    extra.pop("response_format", None)   # model rejected JSON mode, retry without
                elif e.status_code >= 500:
                    self._key_index += 1
                else:
                    raise LLMError(last_error) from e
            except groq.APIConnectionError as e:
                last_error = f"connection error: {e}"
                self._key_index += 1
        raise LLMError(f"Groq failed after {self.MAX_ATTEMPTS} attempts ({last_error}).")

    # ------------------------------------------------------------------ claude

    def _claude(self, system, user, max_tokens, model, effort=None):
        """Claude call. No temperature: current Claude models (Opus 5.5, Sonnet 5.5) reject it.
        Thinking is on by default on these models; only text blocks are returned."""
        try:
            import anthropic
        except ImportError as e:
            raise LLMError("WRITER=claude / CRITIC=claude need the 'anthropic' package: pip install anthropic") from e
        kwargs = {"api_key": self.cfg.anthropic_key}
        if self.cfg.anthropic_base_url:
            kwargs["base_url"] = self.cfg.anthropic_base_url
        client = anthropic.Anthropic(**kwargs)
        req = dict(model=model, system=system, max_tokens=max_tokens,
                   messages=[{"role": "user", "content": user}])
        if effort:
            req["output_config"] = {"effort": effort}
        try:
            if not self.cfg.anthropic_base_url:
                # direct Anthropic API: re-run on a fallback model if a safety classifier declines
                resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                   fallbacks="default", **req)
            else:                      # proxies may not accept beta parameters
                resp = client.messages.create(**req)
        except anthropic.RateLimitError as e:
            raise LLMError(f"Claude rate limit: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude HTTP {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"Claude connection error: {e}") from e
        self.calls += 1
        if getattr(resp, "usage", None):
            self.tokens += (resp.usage.input_tokens or 0) + (resp.usage.output_tokens or 0)
        if resp.stop_reason == "refusal":
            raise LLMError("Claude declined the request (refusal)")
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def _is_daily(err) -> bool:
    """Groq says 'tokens per day (TPD)' / 'requests per day (RPD)', or asks for a wait of many minutes."""
    text = str(err)
    if re.search(r"per day|\bTPD\b|\bRPD\b", text, re.I):
        return True
    try:
        value = err.response.headers.get("retry-after")
        return bool(value) and float(value) > 600
    except Exception:
        return False


def _retry_after(err, default: int) -> int:
    try:
        value = err.response.headers.get("retry-after")
        return max(1, min(120, int(float(value)) + 1)) if value else default
    except Exception:
        return default
