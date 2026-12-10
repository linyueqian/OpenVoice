import asyncio
import inspect
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from . import speech
from .app import create_app, wav

TTS = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
CLIP = wav(b"\1\0" * 2400)
FMT, DATA = CLIP[12:36], CLIP[36:]  # the "fmt " chunk; "data", its size and the samples


def riff(*chunks):
    body = b"WAVE" + b"".join(chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


# No samples, behind a LIST chunk as ffmpeg writes one: longer than a bare 44-byte header, still empty.
EMPTY = riff(FMT, b"LIST\x0a\0\0\0INFOISFT\0\0", b"data\0\0\0\0")


async def body(*parts, wait=0):
    """A reply body the client reads as it arrives (MockTransport reads a bytes body before the host sees it)."""
    await asyncio.sleep(wait)
    for part in parts:
        yield part


@pytest.fixture
def tts(monkeypatch):
    """A host with speech output on (Labs) and a fake speech server; `reply` sets what the server answers."""
    for k in ("HOST", "TOKEN", "TTS_MODEL", "TTS_KEY", "LLM_URL", "MT_URL", "MCP", "NOTES", "TOOLS"):
        monkeypatch.delenv("OPENVOICE_" + k, raising=False)
    monkeypatch.setenv("OPENVOICE_ASR_FAST_URL", "none")
    monkeypatch.setenv("OPENVOICE_LABS", "1")
    monkeypatch.setenv("OPENVOICE_TTS_URL", "http://tts/")
    state = dict(calls=[], reply=lambda req: httpx.Response(200, content=CLIP, headers={"content-type": "audio/wav"}))

    async def serve(req):
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": TTS}]})
        assert (req.url.host, req.url.path) == ("tts", "/v1/audio/speech")
        state["calls"].append(json.loads(req.read()))
        state["auth"] = req.headers.get("authorization")
        out = state["reply"](req)
        return await out if inspect.isawaitable(out) else out
    state["client"] = lambda: TestClient(create_app(httpx.MockTransport(serve)), base_url="http://127.0.0.1")
    return state


def test_speak_returns_the_servers_wav(tts):
    with tts["client"]() as c:
        r = c.post("/v1/speak", json={"text": "It is 3 p.m.", "voice": "vivian", "language": "en-US"})
        plain = c.post("/v1/speak", json={"text": "Hi"})
        assert c.get("/v1/capabilities").json()["speak"] == dict(enabled=True, model=TTS)
        assert c.get("/v1/health").json()["backends"]["tts"] == dict(ok=True, model=TTS, local=False, host="tts")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content == CLIP
    assert r.headers["server-timing"].startswith("tts;dur=") and plain.status_code == 200
    # The server's own language names; no voice or language when the request has none (the server's defaults).
    assert tts["calls"] == [dict(model=TTS, input="It is 3 p.m.", response_format="wav", voice="vivian", language="English"),
                            dict(model=TTS, input="Hi", response_format="wav")]


def test_speak_sends_the_tts_key_to_the_speech_server(tts, monkeypatch):
    monkeypatch.setenv("OPENVOICE_TTS_URL", "https://tts")
    monkeypatch.setenv("OPENVOICE_TTS_KEY", "tts-key")
    with tts["client"]() as c:
        assert c.post("/v1/speak", json={"text": "Hi"}).status_code == 200
    assert tts["auth"] == "Bearer tts-key"


@pytest.mark.parametrize("language, sent", [("zh-Hant", "Chinese"), ("auto", None), ("yue", None)])
def test_speak_sends_a_language_the_server_knows(tts, language, sent):
    with tts["client"]() as c:
        assert c.post("/v1/speak", json={"text": "Hi", "language": language}).status_code == 200
    assert tts["calls"][0].get("language") == sent


@pytest.mark.parametrize("labs, url", [(None, "http://tts"), ("1", None), ("1", "none")])
def test_speak_is_off_without_labs_and_a_server(tts, monkeypatch, labs, url):
    # With Labs off, even settings that would stop the host (a key for http off the device) do nothing.
    monkeypatch.setenv("OPENVOICE_TTS_KEY", "tts-key")
    for name, value in (("OPENVOICE_LABS", labs), ("OPENVOICE_TTS_URL", url)):
        if value is None:
            monkeypatch.delenv(name)
        else:
            monkeypatch.setenv(name, value)
    with tts["client"]() as c:
        r = c.post("/v1/speak", json={"text": "Hi"})
        assert c.get("/v1/capabilities").json()["speak"] == dict(enabled=False, model=None)
        assert "tts" not in c.get("/v1/health").json()["backends"]
    assert r.status_code == 409 and r.json()["error"]["code"] == "speak_off"
    assert tts["calls"] == []


def raises(exc):
    def reply(req):
        raise exc
    return reply


async def slow(req):
    await asyncio.sleep(1)
    return httpx.Response(200, content=CLIP)


@pytest.mark.parametrize("reply, status, code", [
    (raises(httpx.ConnectError("offline")), 503, "backend_unavailable"),
    (raises(httpx.ReadTimeout("slow")), 503, "backend_unavailable"),
    (raises(httpx.RemoteProtocolError("cut")), 503, "backend_unavailable"),
    (slow, 503, "backend_unavailable"),  # past MAX_SECONDS
    (lambda req: httpx.Response(500, json={"error": {"message": "boom"}}), 502, "tts_failed"),
    (lambda req: httpx.Response(500, content=CLIP), 502, "tts_failed"),  # an error status, whatever the body
    (lambda req: httpx.Response(200, content=body(CLIP, wait=1)), 503, "backend_unavailable"),  # body past MAX_SECONDS
    (lambda req: httpx.Response(200, content=body(b"\x1f\x8b..."), headers={"content-encoding": "gzip"}), 502, "tts_failed"),
    (lambda req: httpx.Response(200, json={"error": {"message": "unknown voice", "type": "BadRequestError"}}), 502, "tts_failed"),
    (lambda req: httpx.Response(200, content=EMPTY), 502, "tts_failed"),
    (lambda req: httpx.Response(200, content=riff(FMT, b"data\0\0\0\0", b"LIST\4\0\0\0abcd")), 502, "tts_failed"),
    (lambda req: httpx.Response(200, content=riff(FMT, b"data\x08\0\0\0\1")), 502, "tts_failed"),  # shorter than it says
    (lambda req: httpx.Response(200, content=riff(DATA)), 502, "tts_failed"),  # no format chunk
    (lambda req: httpx.Response(200, content=riff(DATA, FMT)), 502, "tts_failed"),  # audio before its format
    (lambda req: httpx.Response(200, content=CLIP[:8] + b"AVI " + CLIP[12:]), 502, "tts_failed"),  # RIFF, not a WAV
    (lambda req: httpx.Response(200, content=CLIP + CLIP), 502, "tts_failed"),  # past MAX_BYTES
])
def test_speak_failures_are_errors_never_partial_audio(tts, monkeypatch, reply, status, code):
    monkeypatch.setattr(speech, "MAX_SECONDS", 0.2)
    monkeypatch.setattr(speech, "MAX_BYTES", len(CLIP))
    tts["reply"] = reply
    with tts["client"]() as c:
        r = c.post("/v1/speak", json={"text": "A long answer."})
    assert r.status_code == status and r.json()["error"]["code"] == code
    assert r.json()["error"]["retryable"] is True


@pytest.mark.parametrize("content", [CLIP, CLIP + CLIP, body(CLIP, wait=1)])  # whole, past MAX_BYTES, past MAX_SECONDS
def test_speak_refuses_a_clip_cut_off_at_the_models_length_limit(tts, monkeypatch, content):
    """2000 Chinese characters ran past the stock config's limit (about 230 s): the same text stops again, so the cut-off
    is the answer even when the body would fail too."""
    monkeypatch.setattr(speech, "MAX_SECONDS", 0.2)
    monkeypatch.setattr(speech, "MAX_BYTES", len(CLIP))
    tts["reply"] = lambda req: httpx.Response(200, content=content, headers={"x-audio-truncated": "true"})
    with tts["client"]() as c:
        r = c.post("/v1/speak", json={"text": "A long answer."})
    assert r.status_code == 413 and r.json()["error"] == dict(
        code="text_too_long", message="The speech is longer than the model makes in one call: send less text.", retryable=False)


# A chunk of odd size, padded; a writer that streams and leaves the data size unknown (0xFFFFFFFF).
@pytest.mark.parametrize("clip", [riff(FMT, b"LIST\3\0\0\0abc\0", DATA), riff(FMT, b"data\xff\xff\xff\xff" + DATA[8:])])
def test_speak_returns_other_whole_wavs(tts, clip):
    tts["reply"] = lambda req: httpx.Response(200, content=clip)
    with tts["client"]() as c:
        r = c.post("/v1/speak", json={"text": "Hi"})
    assert r.status_code == 200 and r.content == clip


@pytest.mark.parametrize("body", [{}, {"text": ""}, {"text": "x" * 2001}, {"text": "Hi", "voice": "a b"},
                                  {"text": "Hi", "language": "en_US"}, {"text": "Hi", "speed": 2}])
def test_speak_rejects_bad_requests(tts, body):
    with tts["client"]() as c:
        r = c.post("/v1/speak", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
    assert tts["calls"] == []
