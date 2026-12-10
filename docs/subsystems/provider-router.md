# Provider Router

Status: Listen milestone, on `main`. Code: `host/router/__init__.py`.

**Owns:** which server and model serve each stage. **Used by:** [voice-sessions](voice-sessions.md), which calls the routes and probes them for `GET /v1/health`.

Each stage goes to one OpenAI-compatible server. The defaults use loopback, and environment settings can override the server and model.

| Stage | Settings | Default |
|---|---|---|
| `asr` | `OPENVOICE_ASR_URL`, `OPENVOICE_ASR_MODEL` | `http://127.0.0.1:8100`, Qwen/Qwen3-ASR-1.7B |
| `asr_fast` (`speed: "fast"`, live partials) | `OPENVOICE_ASR_FAST_URL`, `OPENVOICE_ASR_FAST_MODEL` | `http://127.0.0.1:8103` (the server `start_local.sh` starts), Qwen3-ASR-1.7B-4bit; `none` turns it off |
| `llm` (clean-up, summaries, respond) | `OPENVOICE_LLM_URL`, `OPENVOICE_LLM_MODEL` | `http://127.0.0.1:8101`, mlx-community/Qwen3-4B-Instruct-2507-4bit |
| `mt` (translation) | `OPENVOICE_MT_URL`, `OPENVOICE_MT_MODEL` | the `llm` route |
| `embed` ([notes](knowledge-base.md#notes-folders), `/v1/embeddings`) | `OPENVOICE_EMBED_URL`, `OPENVOICE_EMBED_MODEL` | `http://127.0.0.1:8106`, Qwen/Qwen3-Embedding-0.6B |
| `tts` ([speech output](tts-director.md), Labs, `/v1/audio/speech`) | `OPENVOICE_TTS_URL`, `OPENVOICE_TTS_MODEL` | none (the stage exists only with `OPENVOICE_LABS=1` and the URL set), Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice |

- **Health:** `asr` down makes the host `down`; `llm` down makes it `degraded`, because transcription still works. A separate `mt` route is probed too, `embed` when notes are on, and `tts` when speech output is on; none of them changes the status.
- **Local by default.** Model requests ignore environment proxy settings (`trust_env=False`). A non-loopback `OPENVOICE_*_URL` sends the stage's audio or text off the device. Under Local First, configure an off-device server only with the user's opt-in for that stage.
- **Another server for a stage**, the user's own or a paid cloud model, with its API key (`OPENVOICE_<STAGE>_KEY`): see [cloud-provider](cloud-provider.md). Health reports each stage's `local` and `host`.

Routing by language, capability or privacy will build on this table.
