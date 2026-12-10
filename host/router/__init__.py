"""Provider router: which server and model serve each stage of a request.

Every route is an OpenAI-compatible server: local by default (vllm-metal on a Mac, vLLM on a GPU), or one the user
configures for that stage, their own or a paid cloud model (docs/subsystems/cloud-provider.md). Configured by
environment variables, so a model can be swapped without code changes.
"""
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

LOOPBACK = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class Route:
    url: str
    model: str
    key: str = field(default="", repr=False)  # the server's API key, sent as a bearer token; never logged

    @property
    def host(self):
        return urlsplit(self.url).hostname or ""

    @property
    def local(self):
        """On this device: what the stage sends stays here."""
        return self.host in LOOPBACK


class Keys(httpx.Auth):
    """Adds each route's API key to the requests sent to that route's server, and to no other."""

    def __init__(self, routes):
        # The longest base first, so a route with a path wins over another on the same server.
        self.keys = sorted(((r.url + "/", r.key) for r in routes.values() if r.key), key=lambda pair: -len(pair[0]))

    def auth_flow(self, request):
        url = str(request.url)
        for base, key in self.keys:
            if url.startswith(base):
                request.headers["Authorization"] = f"Bearer {key}"
                break
        yield request


def load():
    """Stage -> Route from the environment. Optional stages appear only when configured. A stage's API key is
    OPENVOICE_<STAGE>_KEY; it goes only over https, or to a server on this device."""
    env = os.environ.get
    def route(stage, url, model, key=""):
        r = Route(env(f"OPENVOICE_{stage}_URL", url).rstrip("/"), env(f"OPENVOICE_{stage}_MODEL", model),
                  env(f"OPENVOICE_{stage}_KEY", key))
        if r.key and not r.local and urlsplit(r.url).scheme != "https":
            raise ValueError(f"OPENVOICE_{stage}_URL must use https to send its API key off this device.")
        return r
    routes = {"asr": route("ASR", "http://127.0.0.1:8100", "Qwen/Qwen3-ASR-1.7B"),
              "llm": route("LLM", "http://127.0.0.1:8101", "mlx-community/Qwen3-4B-Instruct-2507-4bit")}
    # Translation model (e.g. a Hy-MT2 build); defaults to the text model, so one model covers every stage.
    llm = routes["llm"]
    same = env("OPENVOICE_MT_URL", llm.url).rstrip("/") == llm.url
    routes["mt"] = route("MT", llm.url, llm.model, llm.key if same else "")
    # Faster speech model, chosen per request with speed="fast" (Qwen3-ASR with a 4-bit decoder). The default is the
    # server host/workers/start_local.sh starts; "none" turns the fast route off.
    if env("OPENVOICE_ASR_FAST_URL", "http://127.0.0.1:8103") != "none":
        routes["asr_fast"] = route("ASR_FAST", "http://127.0.0.1:8103", "Qwen3-ASR-1.7B-4bit")
    # Embedding model for the user's notes (host/sessions/notes.py); used only when OPENVOICE_NOTES is set.
    routes["embed"] = route("EMBED", "http://127.0.0.1:8106", "Qwen/Qwen3-Embedding-0.6B")
    # Speech output (Labs until Speak): a /v1/audio/speech server such as vLLM-Omni. Only with Labs on and a URL set (no
    # local default yet): with Labs off, its settings and key do nothing.
    if env("OPENVOICE_LABS") == "1" and env("OPENVOICE_TTS_URL", "none") not in ("", "none"):
        routes["tts"] = route("TTS", "", "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice")
    return routes
