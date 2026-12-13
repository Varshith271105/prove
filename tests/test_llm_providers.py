"""The Anthropic (Claude Messages API) provider and fallback across providers, with every HTTP call mocked."""
import base64

import pytest

from prove import llm
from prove.llm import File, LLMError, ModelSpec, Reply, Router

CLAUDE = ModelSpec("anthropic", "claude-opus-5-5")


def claude_ok(text, stop="end_turn", usage=None):
    return Reply(200, {"content": [{"type": "text", "text": text}], "stop_reason": stop,
                       "usage": usage or {"input_tokens": 10, "output_tokens": 5}}, {})


def gemini_ok(text):
    return Reply(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}, {})


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def scripted(replies, chain, **kw):
    calls, clock = [], Clock()

    def send(spec, request):
        calls.append(str(spec))
        reply = replies[str(spec)].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return Router({"writer": chain}, send=send, sleep=clock.sleep, clock=clock, cache_dir=None, **kw), calls, clock


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers, self.text = status, body, headers or {}, str(body)

    def json(self):
        return self._body


@pytest.fixture
def http(monkeypatch):
    """requests.post replaced: answers come from a queue per URL host, every request is recorded."""
    sent, answers = [], {}

    def post(url, json=None, headers=None, timeout=None):
        sent.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        host = "anthropic" if "anthropic.com" in url else "gemini" if "googleapis" in url else "other"
        reply = answers[host].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm.requests, "post", post)
    return sent, answers


# --- request and answer shapes ---------------------------------------------------------

def test_claude_request_has_system_max_tokens_and_no_sampling_settings():
    request = llm.build_request(CLAUDE, ["Summarise this."], "Be brief.", 0.2, False)
    assert request["model"] == "claude-opus-5-5"
    assert request["system"] == "Be brief."
    assert request["max_tokens"] == llm.ANTHROPIC_MAX_TOKENS
    assert request["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Summarise this."}]}]
    assert "temperature" not in request and "top_p" not in request  # this API version refuses them


def test_claude_takes_images_and_pdfs_as_content_blocks(tmp_path):
    png, pdf = tmp_path / "f.png", tmp_path / "p.pdf"
    png.write_bytes(b"\x89PNG fake")
    pdf.write_bytes(b"%PDF-1.4 fake")
    request = llm.build_request(CLAUDE, [File(str(png)), File(str(pdf)), "What is shown?"], None, None, False)
    image, document, text = request["messages"][0]["content"]
    assert image == {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.b64encode(b"\x89PNG fake").decode()}}
    assert document["type"] == "document" and document["source"]["media_type"] == "application/pdf"
    assert text == {"type": "text", "text": "What is shown?"}
    assert "system" not in request


def test_claude_can_handle_pictures_but_not_other_formats_or_image_output(tmp_path):
    assert llm.can_handle(CLAUDE, [File(str(tmp_path / "a.png")), "q"], None, False)
    assert not llm.can_handle(CLAUDE, [File(str(tmp_path / "a.tiff")), "q"], None, False)
    assert not llm.can_handle(CLAUDE, ["draw a cat"], None, True)  # only Gemini makes images


def test_claude_answer_text_and_unusable_answers():
    body = {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "Hello "}, {"type": "text", "text": "there"}],
            "stop_reason": "end_turn"}
    assert llm.extract(CLAUDE, body, False) == "Hello there"
    assert llm.extract(CLAUDE, {**body, "stop_reason": "max_tokens"}, False) is None  # cut off
    assert llm.extract(CLAUDE, {**body, "stop_reason": "refusal"}, False) is None
    assert llm.extract(CLAUDE, {"content": [], "stop_reason": "end_turn"}, False) is None
    assert llm.extract(CLAUDE, {"type": "error"}, False) is None


def test_claude_tokens_add_input_and_output():
    assert Router._tokens({"usage": {"input_tokens": 120, "output_tokens": 30}}) == 150
    assert Router._tokens({"usage": {"total_tokens": 7}}) == 7


def test_http_send_posts_to_the_messages_api_with_key_and_version(http, monkeypatch):
    sent, answers = http
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    answers["anthropic"] = [FakeResponse(200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"},
                                         {"request-id": "req_1"})]
    reply = llm.http_send(CLAUDE, {"model": "claude-opus-5-5", "messages": [], "_timeout": 90})
    assert reply.status == 200 and reply.headers["request-id"] == "req_1"
    assert sent[0]["url"] == "https://api.anthropic.com/v1/messages"
    assert sent[0]["headers"]["x-api-key"] == "test-key-not-real"
    assert sent[0]["headers"]["anthropic-version"] == llm.ANTHROPIC_VERSION
    assert "_timeout" not in sent[0]["json"] and sent[0]["timeout"] == (20, 90)


def test_http_send_turns_network_errors_into_connection_errors(http, monkeypatch):
    _, answers = http
    answers["anthropic"] = [llm.requests.ConnectionError("refused")]
    with pytest.raises(ConnectionError):
        llm.http_send(CLAUDE, {"model": "x", "messages": []})
    with pytest.raises(ConnectionError, match="unknown provider"):
        llm.http_send(ModelSpec("nobody", "m"), {})


# --- choosing and falling back ------------------------------------------------------------------

def test_claude_answers_through_the_real_send_when_gemini_is_busy(http, monkeypatch, tmp_path):
    sent, answers = http
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-test")
    answers["gemini"] = [FakeResponse(503, {"error": {"message": "overloaded"}})]
    answers["anthropic"] = [FakeResponse(200, {"content": [{"type": "text", "text": "from claude"}], "stop_reason": "end_turn",
                                               "usage": {"input_tokens": 3, "output_tokens": 2}})]
    router = Router({"writer": "gemini:gemini-x,anthropic:claude-opus-5-5"}, cache_dir=None, sleep=lambda s: None)
    assert router.generate("writer", ["q"]) == "from claude"
    assert router.answered.model == "anthropic:claude-opus-5-5"
    assert router.live_tokens == 5
    assert [s["url"].split("/")[2] for s in sent] == ["generativelanguage.googleapis.com", "api.anthropic.com"]


def test_a_provider_without_a_key_is_skipped_without_a_request(http, monkeypatch):
    sent, answers = http
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-test")
    answers["anthropic"] = [FakeResponse(200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"})]
    router = Router({"writer": "gemini:gemini-x,anthropic:claude-opus-5-5"}, cache_dir=None)
    assert router.generate("writer", ["q"]) == "ok"
    assert len(sent) == 1 and "anthropic" in sent[0]["url"]


def test_no_key_for_any_model_says_which_to_set(monkeypatch):
    for env in llm.KEYS.values():
        monkeypatch.delenv(env, raising=False)
    router = Router({"writer": "gemini:a,anthropic:claude-opus-5-5"}, cache_dir=None)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY.*GEMINI_API_KEY"):
        router.generate("writer", ["q"])


def test_a_refused_key_takes_every_model_of_that_provider_out(monkeypatch):
    refused = Reply(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}, {})
    router, calls, _ = scripted({"anthropic:claude-opus-5-5": [refused], "gemini:a": [gemini_ok("1"), gemini_ok("2")]},
                                "anthropic:claude-opus-5-5,anthropic:claude-sonnet-5-5,gemini:a")
    assert router.generate("writer", ["q"]) == "1"
    assert router.generate("writer", ["q2"]) == "2"
    assert calls == ["anthropic:claude-opus-5-5", "gemini:a", "gemini:a"]  # the second Claude model was never tried
    assert ModelSpec("anthropic", "claude-sonnet-5-5") in router.disabled


def test_overloaded_529_rests_the_model_for_its_retry_after_and_moves_on():
    overloaded = Reply(529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}, {"retry-after": "20"})
    router, calls, clock = scripted({"anthropic:claude-opus-5-5": [overloaded, claude_ok("later")], "gemini:a": [gemini_ok("now")]},
                                    "anthropic:claude-opus-5-5,gemini:a")
    assert router.generate("writer", ["q"]) == "now"
    assert router.ready_at[CLAUDE] == pytest.approx(clock.now + 20)
    assert calls == ["anthropic:claude-opus-5-5", "gemini:a"]


def test_rate_limit_429_honours_retry_after_then_retries_claude():
    limited = Reply(429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}, {"retry-after": "12"})
    router, calls, clock = scripted({"anthropic:claude-opus-5-5": [limited, claude_ok("done")]}, "anthropic:claude-opus-5-5")
    assert router.generate("writer", ["q"]) == "done"
    assert clock.slept == [12.0]


def test_an_unreachable_provider_rests_its_other_models_and_the_next_provider_answers():
    down = ConnectionError("Name or service not known")
    router, calls, _ = scripted({"anthropic:claude-opus-5-5": [down, down, down], "gemini:a": [gemini_ok("ok")]},
                                "anthropic:claude-opus-5-5,anthropic:claude-haiku-5-5,gemini:a")
    assert router.generate("writer", ["q"]) == "ok"
    assert calls == ["anthropic:claude-opus-5-5"] * 3 + ["gemini:a"]  # Haiku sits out the same 30 s


def test_a_truncated_claude_answer_falls_back_to_the_next_model():
    router, calls, _ = scripted({"anthropic:claude-opus-5-5": [claude_ok("half", stop="max_tokens"), claude_ok("half", stop="max_tokens")],
                                 "gemini:a": [gemini_ok("whole")]}, "anthropic:claude-opus-5-5,gemini:a")
    assert router.generate("writer", ["q"]) == "whole"
    assert calls == ["anthropic:claude-opus-5-5", "anthropic:claude-opus-5-5", "gemini:a"]


def test_lead_puts_claude_first_and_prefer_recognises_claude_names():
    router, calls, _ = scripted({"anthropic:claude-opus-5-5": [claude_ok("c")]}, "gemini:a,anthropic:claude-opus-5-5")
    assert router.generate("writer", ["q"], lead="anthropic") == "c"
    router.prefer("writer", "claude-sonnet-5-5")
    assert router.chains["writer"][0] == ModelSpec("anthropic", "claude-sonnet-5-5")


def test_claude_models_are_selectable_from_the_environment(monkeypatch):
    monkeypatch.setenv("PROVE_REFLECTION_MODELS", "anthropic:claude-opus-5-5,gemini:gemini-3.5-flash")
    router = Router(cache_dir=None)
    assert router.chains["reflection"][0] == CLAUDE
    assert any(s.provider == "anthropic" for s in router.chains["writer"])  # the default chains end with Claude


def test_every_provider_failing_gives_one_clear_error():
    router, _, _ = scripted({"anthropic:claude-opus-5-5": [Reply(400, {"error": {"message": "prompt is too long"}}, {})],
                             "gemini:a": [Reply(404, {"error": {"message": "gone"}}, {})]}, "anthropic:claude-opus-5-5,gemini:a")
    with pytest.raises(LLMError, match="prompt is too long.*gone|gone.*prompt is too long"):
        router.generate("writer", ["q"])
