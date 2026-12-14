"""Model access with fallback across Gemini, Groq, Anthropic (Claude) and OpenAI-compatible models.

A "role" (writer, fast, image) maps to an ordered list of `provider:model`.
A request goes to the first model that is available and can take it; busy,
rate-limited or retired models are skipped. A provider without an API key is
skipped without a request, and a key a provider refuses (401/403) takes every
model of that provider out of the run, so the next provider answers at once.
"""
import base64
import hashlib
import json
import mimetypes
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from . import ROOT, log


class LLMError(RuntimeError):
    pass


class LLMBusy(LLMError):
    """No model can answer right now, but waiting will fix it (quota, rate limit, outage).

    Callers that can pause the whole run let this through; everything else treats it as LLMError.
    """

    def __init__(self, reason, retry_after):
        super().__init__(f"{reason}; try again in about {max(int(retry_after // 60), 1)} min")
        self.reason, self.retry_after = reason, retry_after


@dataclass(frozen=True)
class File:
    """An image or PDF attached to a prompt."""

    path: str

    @property
    def mime(self):
        return mimetypes.guess_type(self.path)[0] or "image/png"


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    name: str

    def __str__(self):
        return f"{self.provider}:{self.name}"


@dataclass
class Reply:
    status: int
    body: dict
    headers: dict


_WRITER = (
    "gemini:gemini-3.8-flash,gemini:gemini-3.7-flash,gemini:gemini-3.6-flash,"
    "gemini:gemini-3.5-flash,gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite,"
    "groq:openai/gpt-oss-120b,anthropic:claude-opus-5-5"
)
DEFAULT_CHAINS = {
    "writer": _WRITER,
    "reflection": _WRITER,
    "fast": (
        "gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite,groq:openai/gpt-oss-120b,"
        "groq:qwen/qwen3.8-27b,gemini:gemini-3.5-flash,anthropic:claude-haiku-5-5"
    ),
    "image": "gemini:gemini-3.1-flash-image,gemini:gemini-3.1-flash-lite-image",
}

# Seconds to wait for one whole answer. A request that hangs is given up and the next model tried, so a call
# can no longer sit silent for hours; Router.max_total caps one call across every model and retry.
WAIT = {"writer": 420, "reflection": 420, "fast": 120, "image": 180}

GROQ_TOKEN_LIMIT = 8000
# Providers that take the OpenAI chat request. Add a key to .env and name its models in a chain, for example
# PROVE_REFLECTION_MODELS="gemini:gemini-3.5-flash,mistral:mistral-large-latest", to review with another model family.
OPENAI_COMPATIBLE = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1/chat/completions", "MISTRAL_API_KEY"),
    "cerebras": ("https://api.cerebras.ai/v1/chat/completions", "CEREBRAS_API_KEY"),
    "deepseek": ("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY"),
}


# Anthropic's Messages API (https://api.anthropic.com/v1/messages). Claude models take images and PDFs as content blocks.
# On this API version a request must not send temperature/top_p/top_k, so build_request leaves them out for Claude.
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_MAX_TOKENS = 16000  # an answer arrives in one piece (no streaming), so keep it under the HTTP timeout
ANTHROPIC_FILES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")
KEYS = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", **{name: env for name, (_, env) in OPENAI_COMPATIBLE.items()},
        # subscriptions connected in Settings (server/connect.ts): the value is the CLI's path, set only once signed in
        "claude-code": "PROVE_CLAUDE_CODE", "codex": "PROVE_CODEX"}
# A connected subscription goes first in every text chain; API-key models stay behind it as the fallback.
CONNECTED = (("PROVE_CLAUDE_CODE", "claude-code:sonnet"), ("PROVE_CODEX", "codex:default"))


def cli_send(spec, request):
    """One answer from a connected subscription's CLI. Claude Code runs with all its tools off; Codex runs read-only
    inside Prove's sandbox, so a prompt (which may quote an uploaded paper) cannot make it read or change files."""
    import subprocess
    import tempfile

    from . import sandbox

    system = "\n\n".join(m["content"] for m in request["messages"] if m["role"] == "system")
    prompt = "\n\n".join(m["content"] for m in request["messages"] if m["role"] != "system")
    wait = request.get("_timeout", 300)
    with tempfile.TemporaryDirectory(prefix="prove_cli_") as tmp:  # empty: no project files or instructions picked up
        work = Path(tmp)
        try:
            if spec.provider == "claude-code":
                (work / "system.md").write_text(system or "You are a careful academic writing assistant.", encoding="utf-8")
                env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
                done = subprocess.run([os.environ["PROVE_CLAUDE_CODE"], "-p", "--output-format", "json", "--model", spec.name,
                                       "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                                       "--system-prompt-file", str(work / "system.md")],
                                      input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      env=env, cwd=work, timeout=wait)
                out, err = done.stdout, done.stderr
                data = json.loads(out) if out.strip().startswith("{") else {}
                text, failed = str(data.get("result") or ""), bool(data.get("is_error")) or done.returncode != 0
            else:
                (work / "prompt.md").write_text((system + "\n\n" if system else "") + prompt, encoding="utf-8")
                args = [os.environ["PROVE_CODEX"], "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
                        "--ignore-user-config", "--ignore-rules", "--color", "never", "-o", "answer.md"]
                if spec.name != "default":
                    args += ["--model", spec.name]
                done = sandbox.run(args + ["-"], work, read=[Path(os.environ["PROVE_CODEX"]).parent],
                                   shared=[Path(os.environ["CODEX_HOME"])], network=True, timeout=wait,
                                   env={"CODEX_HOME": os.environ["CODEX_HOME"]}, stdin_file=work / "prompt.md")
                out, err = done.stdout, done.stderr
                text = (work / "answer.md").read_text(encoding="utf-8") if (work / "answer.md").exists() else ""
                failed = done.returncode != 0 or done.timed_out
        except subprocess.TimeoutExpired as exc:
            raise ConnectionError(f"no answer within {wait}s") from exc
        except (OSError, ValueError, sandbox.SandboxError) as exc:
            raise ConnectionError(str(exc)[:200]) from exc
    if failed or not text.strip():
        problem = (text or err or out)[-300:]
        status = 429 if re.search(r"limit|quota|rate", problem, re.I) else 401 if re.search(r"log ?in|auth|expired", problem, re.I) else 500
        return Reply(status, {"error": {"message": problem.strip()}}, {})
    return Reply(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}, {})


def has_key(provider):
    """Whether this provider's API key is set (an unknown provider counts as having none)."""
    env = KEYS.get(provider)
    return bool(env and os.environ.get(env, "").strip())


def http_send(spec: ModelSpec, request: dict) -> Reply:
    if spec.provider in ("claude-code", "codex"):
        return cli_send(spec, request)
    if spec.provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.name}:generateContent"
        headers = {"x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")}
    elif spec.provider == "anthropic":
        url = ANTHROPIC_URL
        headers = {"x-api-key": os.environ.get("ANTHROPIC_API_KEY", ""), "anthropic-version": ANTHROPIC_VERSION,
                   "content-type": "application/json"}
    elif spec.provider not in OPENAI_COMPATIBLE:
        raise ConnectionError(f"unknown provider '{spec.provider}'")
    else:
        url, env = OPENAI_COMPATIBLE[spec.provider]
        headers = {"Authorization": f"Bearer {os.environ.get(env, '')}"}
    request = dict(request)
    wait = request.pop("_timeout", 300)  # the answer comes all at once, so this is how long to wait for all of it
    try:
        rsp = requests.post(url, json=request, headers=headers, timeout=(20, wait))
    except requests.Timeout as exc:
        raise ConnectionError(f"no answer within {wait}s ({type(exc).__name__})") from exc
    except requests.RequestException as exc:
        raise ConnectionError(str(exc)[:200]) from exc
    try:
        body = rsp.json()
    except ValueError:
        body = {"error": {"message": rsp.text[:200]}}
    return Reply(rsp.status_code, body, dict(rsp.headers))


def _pdf_text(path):
    import pymupdf

    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def build_request(spec, parts, system, temperature, image_out):
    if spec.provider == "gemini":
        out = []
        for p in parts:
            if isinstance(p, File):
                data = base64.b64encode(Path(p.path).read_bytes()).decode()
                out.append({"inline_data": {"mime_type": p.mime, "data": data}})
            else:
                out.append({"text": p})
        request = {"contents": [{"role": "user", "parts": out}], "generationConfig": {}}
        if system:
            request["system_instruction"] = {"parts": [{"text": system}]}
        if temperature is not None:
            request["generationConfig"]["temperature"] = temperature
        if image_out:
            request["generationConfig"]["responseModalities"] = ["IMAGE"]
        else:
            request["generationConfig"]["maxOutputTokens"] = 65536
        return request
    if spec.provider == "anthropic":
        content = []
        for p in parts:
            if isinstance(p, File):
                data = base64.b64encode(Path(p.path).read_bytes()).decode()
                kind = "document" if p.mime == "application/pdf" else "image"
                content.append({"type": kind, "source": {"type": "base64", "media_type": p.mime, "data": data}})
            else:
                content.append({"type": "text", "text": p})
        request = {"model": spec.name, "max_tokens": ANTHROPIC_MAX_TOKENS, "messages": [{"role": "user", "content": content}]}
        if system:
            request["system"] = system
        return request  # no temperature: this API version refuses sampling settings
    text = "\n\n".join(_pdf_text(p.path) if isinstance(p, File) else p for p in parts)
    messages = [{"role": "user", "content": text}]
    if system:
        messages.insert(0, {"role": "system", "content": system})
    request = {"model": spec.name, "messages": messages}
    if temperature is not None:
        request["temperature"] = temperature
    return request


def can_handle(spec, parts, system, image_out):
    if image_out:
        return spec.provider == "gemini"
    if spec.provider == "gemini":
        return True
    if spec.provider == "anthropic":
        return all(p.mime in ANTHROPIC_FILES for p in parts if isinstance(p, File))
    if any(isinstance(p, File) and p.mime != "application/pdf" for p in parts):
        return False
    if spec.provider == "groq":
        chars = len(system or "") + sum(
            len(_pdf_text(p.path)) if isinstance(p, File) else len(p) for p in parts
        )
        return chars / 4 < GROQ_TOKEN_LIMIT * 0.6  # leave room for the answer
    return True


def extract(spec, body, image_out):
    """Return the text (or image bytes) of a successful reply, or None."""
    try:
        if spec.provider == "gemini":
            cand = body["candidates"][0]
            parts = cand["content"]["parts"]
            if image_out:
                for p in parts:
                    blob = p.get("inlineData") or p.get("inline_data")
                    if blob:
                        return base64.b64decode(blob["data"])
                return None
            if cand.get("finishReason") == "MAX_TOKENS":
                return None
            return "".join(p.get("text", "") for p in parts if not p.get("thought")) or None
        if spec.provider == "anthropic":
            if body.get("stop_reason") in ("max_tokens", "refusal"):  # cut off, or declined: not an answer
                return None
            return "".join(b.get("text", "") for b in body["content"] if b.get("type") == "text") or None
        choice = body["choices"][0]
        if choice.get("finish_reason") == "length":
            return None
        return choice["message"]["content"] or None
    except (KeyError, IndexError, TypeError):
        return None


def _cooldown(reply):
    """Seconds to back off after a 429, or None if the daily quota is used up."""
    details = (reply.body.get("error") or {}).get("details") or []
    for d in details:
        if any("PerDay" in (v.get("quotaId") or "") for v in d.get("violations") or []):
            return None
    for d in details:
        match = re.match(r"([\d.]+)s$", d.get("retryDelay") or "")
        if match:
            return float(match.group(1))
    try:
        return float(reply.headers.get("retry-after"))
    except (TypeError, ValueError):
        return 30.0


class Router:
    def __init__(self, chains=None, send=http_send, sleep=time.sleep, clock=time.monotonic,
                 cache_dir=ROOT / ".cache" / "llm", max_wait=900, max_total=1500, need_keys=None):
        first = ",".join(spec for env, spec in CONNECTED if os.environ.get(env))
        chains = chains or {
            role: (first + "," if first and role != "image" else "") + os.environ.get(f"PROVE_{role.upper()}_MODELS", default)
            for role, default in DEFAULT_CHAINS.items()
        }
        self.chains = {role: self._parse(chain) for role, chain in chains.items()}
        self.send, self.sleep, self.clock, self.max_wait, self.max_total = send, sleep, clock, max_wait, max_total
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.ready_at = {}  # spec -> time it may be used again
        self.disabled = {}  # spec -> reason
        self.used = {}  # spec -> successful calls
        self.lock = threading.Lock()
        self.answered = threading.local()  # .model: who answered this thread's last call ("cache" when reused)
        self.ledger = None  # a usage.Ledger, when the caller wants tokens counted
        self.live_tokens = 0  # tokens of model answers this router paid for (cached ones are free), for budgets
        # a model whose provider has no key is skipped without a request; with a stand-in `send` (tests) keys are not needed
        self.need_keys = (send is http_send) if need_keys is None else need_keys

    @staticmethod
    def _parse(chain):
        return [ModelSpec(*item.strip().split(":", 1)) for item in chain.split(",") if item.strip()]

    def prefer(self, role, model):
        """Put a user-chosen model first in a role's list."""
        if not model:
            return
        if ":" not in model:
            model = ("gemini:" if model.startswith(("gemini", "gemma")) else "anthropic:" if model.startswith("claude")
                     else "groq:") + model
        spec = ModelSpec(*model.split(":", 1))
        self.chains[role] = [spec] + [s for s in self.chains.get(role, []) if s != spec]

    def _cache_path(self, role, parts, system, temperature, sample, image_out, lead=None):
        key = [role, system, temperature, sample, image_out] + ([lead] if lead else [])
        h = hashlib.sha256(json.dumps(key).encode())
        for p in parts:
            h.update(b"\0")
            if isinstance(p, File):
                # PDFs embed a build timestamp, so hash their text instead
                h.update(_pdf_text(p.path).encode() if p.mime == "application/pdf"
                         else Path(p.path).read_bytes())
            else:
                h.update(p.encode())
        return self.cache_dir / (h.hexdigest() + (".img" if image_out else ".txt"))

    def generate(self, role, parts, system=None, temperature=None, parse=None, sample=0, image_out=False, lead=None):
        """lead: a provider ("gemini", "groq", ...) whose models are tried first, so independent reviewers can be
        different model families; the rest of the chain still follows if it is busy."""
        parse = parse or (lambda t: t)
        cache = None
        if self.cache_dir:
            cache = self._cache_path(role, parts, system, temperature, sample, image_out, lead)
            if cache.exists():
                raw = cache.read_bytes() if image_out else cache.read_text(encoding="utf-8")
                value = parse(raw)
                if value is not None:
                    self._count("cached", None, self._estimate(parts, system, raw))
                    self.answered.model = "cache"
                    return value

        specs = [s for s in self.chains[role] if can_handle(s, parts, system, image_out)]
        if self.need_keys:
            keyed = [s for s in specs if has_key(s.provider)]
            if specs and not keyed:
                needed = sorted({KEYS.get(s.provider, s.provider) for s in specs})
                where = "Settings in the web app" if os.environ.get("PROVE_NO_DOTENV") else ".env"
                raise LLMError(f"No API key for any '{role}' model: add one of {', '.join(needed)} in {where}.")
            specs = keyed
        if lead:
            specs = [s for s in specs if s.provider == lead] + [s for s in specs if s.provider != lead]
        if not specs:
            raise LLMError(f"No '{role}' model can take this request (too large or has images).")

        errors, bad, waited, started = {}, {}, 0.0, self.clock()
        wait = WAIT.get(role, 300)
        while True:
            if self.clock() - started > self.max_total:
                raise LLMBusy(f"no '{role}' model answered within {self.max_total // 60:.0f} minutes", 300)
            live = [s for s in specs if s not in self.disabled and bad.get(s, 0) < 2]
            if not live:
                reasons = {**errors, **{s: self.disabled[s] for s in specs if s in self.disabled}}
                if any("daily free quota" in r for r in reasons.values()):
                    raise LLMBusy("the free model quota is used up", 3600)
                if any("connection failed" in r or r.startswith("HTTP 5") for r in reasons.values()):
                    raise LLMBusy("the model service is not answering", 300)
                raise LLMError(f"Every '{role}' model failed: " +
                               "; ".join(f"{s}: {r}" for s, r in reasons.items()))
            now = self.clock()
            ready = [s for s in live if self.ready_at.get(s, 0) <= now]
            if not ready:
                pause = min(self.ready_at[s] for s in live) - now
                waited += pause
                if waited > self.max_wait:
                    raise LLMBusy(f"every '{role}' model is rate-limited or busy", 600)
                log(f"   ... models rate-limited, waiting {pause:.0f}s")
                self.sleep(pause)
                continue
            spec = ready[0]
            value, raw, tokens = self._attempt(spec, parts, system, temperature, image_out, parse, errors, bad, wait)
            if value is None:
                continue
            with self.lock:
                self.used[str(spec)] = self.used.get(str(spec), 0) + 1
            self.answered.model = str(spec)
            self._count("live", str(spec), tokens or self._estimate(parts, system, raw))
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(raw) if image_out else cache.write_text(raw, encoding="utf-8")
            return value

    @staticmethod
    def _estimate(parts, system, answer):
        """About four characters a token, when the service does not say."""
        chars = len(system or "") + sum(len(p) for p in parts if isinstance(p, str))
        return (chars + (len(answer) if isinstance(answer, str) else 0)) // 4

    def _count(self, kind, model, tokens):
        if kind == "live":
            with self.lock:
                self.live_tokens += tokens
        if self.ledger:
            self.ledger.record(kind, tokens, model)

    @staticmethod
    def _tokens(body):
        usage = body.get("usageMetadata") or body.get("usage") or {}
        total = usage.get("totalTokenCount") or usage.get("total_tokens") or 0
        if not total and ("input_tokens" in usage or "output_tokens" in usage):  # Anthropic counts the two apart
            total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
        return total

    def _siblings(self, spec):
        """The other models of the same provider in any chain: one key and one service behind them all."""
        return {s for chain in self.chains.values() for s in chain if s.provider == spec.provider and s != spec}

    def _attempt(self, spec, parts, system, temperature, image_out, parse, errors, bad, wait=300):
        request = build_request(spec, parts, system, temperature, image_out)
        request["_timeout"] = wait
        reply = None
        for tries in range(3):
            try:
                reply = self.send(spec, request)
                break
            except ConnectionError as exc:
                errors[spec] = f"connection failed: {exc}"
                if "no answer within" in str(exc):  # a model that hangs once usually hangs again: try the next one
                    log(f"   ... {spec} gave no answer in {wait}s, trying another")
                    break
                log(f"   ... {spec}: connection failed ({str(exc)[:80]}), retrying")
                self.sleep(2 * (tries + 1))
        if reply is None:
            self.ready_at[spec] = self.clock() + 30
            bad[spec] = bad.get(spec, 0) + 1
            if "no answer within" not in errors.get(spec, ""):  # the service itself is unreachable: rest its other models too
                for other in self._siblings(spec):
                    self.ready_at[other] = max(self.ready_at.get(other, 0), self.clock() + 30)
            return None, None, 0

        message = str((reply.body.get("error") or {}).get("message", ""))[:160]
        if reply.status == 200:
            raw = extract(spec, reply.body, image_out)
            value = None if raw is None else parse(raw)
            if value is None:
                errors[spec] = "empty, truncated or unparseable answer"
                bad[spec] = bad.get(spec, 0) + 1
                log(f"   ... {spec} gave an unusable answer, retrying")
            return value, raw, self._tokens(reply.body)
        errors[spec] = f"HTTP {reply.status} {message}"
        if reply.status == 429:
            pause = _cooldown(reply)
            if pause is None:
                self.disabled[spec] = "daily free quota used up"
                log(f"   ... {spec}: daily quota used up")
            else:
                self.ready_at[spec] = self.clock() + pause
        elif reply.status >= 500:  # 500/502/503, and Anthropic's 529 "overloaded"
            try:
                pause = min(max(float(reply.headers.get("retry-after")), 5.0), 300.0)
            except (TypeError, ValueError):
                pause = 45.0
            self.ready_at[spec] = self.clock() + pause
            log(f"   ... {spec} busy ({reply.status}), trying another")
        elif reply.status in (401, 403):  # the key is refused: every model behind it would be too
            self.disabled[spec] = errors[spec]
            for other in self._siblings(spec):
                self.disabled.setdefault(other, f"{spec.provider} refused the API key ({errors[spec]})")
            log(f"   ... {spec.provider} refused the API key, using the other providers")
        elif reply.status == 404:
            self.disabled[spec] = errors[spec]
        else:  # 400 / 413: this request does not fit this model
            bad[spec] = 2
        return None, None, 0


_router = None


def get_router() -> Router:
    global _router
    if _router is None:
        _router = Router()
    return _router
