"""Who looks at the stills. Services are listed in ai_providers.json; three dialects cover them all:
Claude through Anthropic's own library, everything OpenAI-compatible, and Ollama's own interface
(only that one lets us ask for a context long enough for pictures)."""
import base64
import json
import os
import re
import time
import urllib.parse

from .outputs import request, secret_of

with open(os.path.join(os.path.dirname(__file__), "ai_providers.json"), encoding="utf-8") as _f:
    PROVIDERS = {k: v for k, v in json.load(_f).items() if not k.startswith("_")}

PATIENCE = 900          # seconds; a local model on a small computer needs its time
CONTEXT = 16384         # tokens asked for at Ollama; its default of 4096 is too short for pictures plus instructions


class Unusable(Exception):
    """The service answered, but not with something to work with. Asking for less at once may help."""


def read_json(text):
    """The first JSON object in an answer. Small models like to wrap it in thoughts and code fences."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start = text.find("{")
    if start < 0:
        raise Unusable("no JSON in the answer")
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except ValueError:
        raise Unusable("the answer is cut off or not valid JSON") from None


class Provider:
    def __init__(self, name, key="", model="", url="", client=None, sleep=time.sleep):
        if name not in PROVIDERS:
            raise ValueError(f"Unknown AI service {name!r}. Known: {', '.join(PROVIDERS)}")
        self.name, self.info = name, PROVIDERS[name]
        self.key, self.model = key, model or self.info.get("model", "")
        self.url = (url or self.info.get("url", "")).rstrip("/")
        self.client, self.sleep = client, sleep
        self.used, self.schema_in_prompt = [0, 0], False
        self.per_request, self.label, self.local = self.info["per_request"], self.info["label"], bool(self.info.get("local"))
        if name == "custom" and self.url:             # whether pictures leave the house depends on the address
            host = urllib.parse.urlsplit(self.url).hostname or ""
            self.local = host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local") or bool(re.match(r"(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.", host))

    def models(self):
        """Names to choose from. Not every one of them can look at pictures; the test finds out."""
        if self.info["api"] == "anthropic":
            return [m.id for m in self._claude().models.list()]
        if self.info["api"] == "ollama":
            return sorted(m["name"] for m in self._ask("GET", "/api/tags").get("models", []))
        return sorted(str(m.get("id", "")).removeprefix("models/") for m in self._ask("GET", "/models").get("data", []))

    def judge(self, system, schema, parts):
        """parts: [(text, jpeg bytes)]. Returns the parsed answer or raises Unusable."""
        if not self.model:
            raise ValueError(f"{self.label}: no model chosen")
        return {"anthropic": self._judge_claude, "openai": self._judge_openai, "ollama": self._judge_ollama}[self.info["api"]](system, schema, parts)

    # ---- Claude
    def _claude(self):
        if self.client is None:
            try:
                import anthropic
            except ModuleNotFoundError:
                raise ValueError("Claude needs Anthropic's library, which is not installed yet") from None
            self.client = anthropic.Anthropic(**({"api_key": self.key} if self.key else {}))
        return self.client

    def _judge_claude(self, system, schema, parts):
        content = []
        for text, jpeg in parts:
            content.append({"type": "text", "text": text})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(jpeg).decode()}})
        client = self._claude()
        try:
            reply = client.beta.messages.create(
                model=self.model, max_tokens=16000, system=system,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",   # violent scenes may be declined
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": content}])
        except Exception as e:                        # the library's own errors, said in one line
            if type(e).__module__.split(".")[0] != "anthropic":
                raise
            raise ConnectionError(f"{self.label}: {getattr(e, 'message', None) or e}") from e
        usage = getattr(reply, "usage", None)
        self._count(getattr(usage, "input_tokens", 0), getattr(usage, "output_tokens", 0))
        if reply.stop_reason != "end_turn":
            raise Unusable({"refusal": "declined", "max_tokens": "answer too long"}.get(reply.stop_reason, str(reply.stop_reason)))
        return read_json(next((b.text for b in reply.content if b.type == "text"), ""))

    # ---- everything that speaks the OpenAI dialect
    def _judge_openai(self, system, schema, parts):
        content = []
        for text, jpeg in parts:
            url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
            content += [{"type": "text", "text": text}, {"type": "image_url", "image_url": url if self.info.get("image") == "string" else {"url": url}}]
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
        if self.info.get("max_tokens"):
            body["max_tokens"] = self.info["max_tokens"]
        try:
            if self.schema_in_prompt:
                raise LookupError
            answer = self._ask("POST", "/chat/completions", {**body, "response_format": {"type": "json_schema", "json_schema": {"name": "direction", "strict": True, "schema": schema}}})
        except (ConnectionError, LookupError) as e:
            if isinstance(e, ConnectionError) and getattr(e, "status", None) not in (400, 415, 422, 501):
                raise
            body["messages"][0]["content"] = f"{system}\n\nAnswer with a single JSON object and nothing else, following this JSON schema:\n{json.dumps(schema)}"
            answer = self._ask("POST", "/chat/completions", body)
            self.schema_in_prompt = True              # it works without the schema feature: do not try again
        usage = answer.get("usage") or {}
        self._count(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        choice = (answer.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        if message.get("refusal") or choice.get("finish_reason") == "content_filter":
            raise Unusable("declined")
        text = message.get("content")
        return read_json("".join(p.get("text", "") for p in text) if isinstance(text, list) else text)

    # ---- Ollama
    def _judge_ollama(self, system, schema, parts):
        answer = self._ask("POST", "/api/chat", {
            "model": self.model, "stream": False, "format": schema, "options": {"num_ctx": CONTEXT, "num_predict": 4000},
            "messages": [{"role": "system", "content": system}, {
                "role": "user", "content": "\n\n".join(text for text, _ in parts), "images": [base64.b64encode(jpeg).decode() for _, jpeg in parts]}]})
        self._count(answer.get("prompt_eval_count"), answer.get("eval_count"))
        return read_json((answer.get("message") or {}).get("content"))

    # ---- shared
    def _count(self, read, written):
        self.used = [self.used[0] + (read or 0), self.used[1] + (written or 0)]

    def _ask(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        for attempt in range(5):
            try:
                return json.loads(request(method, self.url + path, body, headers, timeout=PATIENCE if body else 10) or b"{}")
            except ConnectionError as e:
                status = getattr(e, "status", None)
                if status in (429, 500, 502, 503, 529) and attempt < 4 and body:        # busy or over the limit per minute
                    self.sleep(min(90, float(getattr(e, "retry_after", None) or 5 * 2 ** attempt)))
                    continue
                if status is None and self.local:
                    raise ConnectionError(f"{self.label} does not answer at {self.url}. Is it running?") from e
                reason = _reason(getattr(e, "body", b""))
                problem = ConnectionError(f"{self.label}: {reason or e}")
                problem.status = status
                raise problem from e
            except ValueError:
                raise ConnectionError(f"{self.label}: {self.url} does not answer like an AI service") from None


def _reason(body):
    """The service's own words from an error answer, if there are any."""
    try:
        data = json.loads(body or b"")
        data = data[0] if isinstance(data, list) else data
        error = data.get("error", data.get("message", ""))
        return str(error.get("message", "") if isinstance(error, dict) else error)[:300]
    except (ValueError, AttributeError, IndexError):
        return ""


def from_setup(setup, name=None, environ=os.environ):
    """The service chosen in the setup:  "ai": {"use": "ollama", "services": {"ollama": {"model": "..."}}}"""
    ai = setup.get("ai", {})
    name = name or ai.get("use") or "claude"
    if name not in PROVIDERS:
        raise ValueError(f"Unknown AI service {name!r}. Known: {', '.join(PROVIDERS)}")
    entry = ai.get("services", {}).get(name, {})
    key = secret_of(entry, PROVIDERS[name]["label"], environ)
    if PROVIDERS[name].get("key") and not PROVIDERS[name].get("key_optional") and not key:
        raise ValueError(f"{PROVIDERS[name]['label']}: the API key is missing")
    return Provider(name, key, entry.get("model", ""), entry.get("url", ""))
