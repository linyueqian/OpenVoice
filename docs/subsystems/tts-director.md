# TTS Director

Status: speech output is a Labs feature on `main`, until the Speak milestone. Code: `host/sessions/speech.py`. The director below is planned for Speak.

**Owns:** turning text into speech. **Used by:** clients that read an answer aloud, through [`POST /v1/speak`](../reference.md#post-v1speak-labs).

## Speech output (Labs)

A client sends text and gets the whole speech back as one WAV. A voice answer is two calls: `POST /v1/dictate` (or `/v1/listen`) in respond mode for the text, then `POST /v1/speak` with that text.

- **On:** `OPENVOICE_LABS=1` and `OPENVOICE_TTS_URL`, an OpenAI-compatible `/v1/audio/speech` server. The [provider router](provider-router.md) adds the `tts` stage only when the URL is set, so a host without one has no speech output and `/v1/speak` answers `409 speak_off`.
- **Server:** vLLM-Omni serving Qwen3-TTS, `vllm-omni serve Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice --omni --trust-remote-code --port 8104` on a GPU ([model-workers](model-workers.md)). It returns 24 kHz mono WAV. `voice` picks one of the model's speakers (`vivian`, `ryan`, ...); without it the server uses its default. `language` is passed on as the model's own name for it (`English`, `Chinese`, ...); without it the model guesses.
- **Whole or nothing:** the host returns the server's WAV only when it is a WAV with audio in it and the server did not mark it cut off at the model's length limit (`X-Audio-Truncated`, which vLLM-Omni sends). A cut-off clip is `413 text_too_long`, because the same text would stop again; other bad replies are `502 tts_failed`, and a server that can't be reached is `503 backend_unavailable`. Reading half an answer aloud would mislead, so there is no partial result.
- **Bounded:** text is 1 to 2000 characters; a client reads longer text a paragraph at a time. One call has 120 s and 32 MB, and holds one of the `OPENVOICE_MAX_SESSIONS` slots while it runs. The stock vLLM-Omni config makes up to about 230 s of speech per call: 1983 English characters took 16 s for 140 s of speech, 800 Chinese characters 19 s for 170 s, and 2000 Chinese characters ran past the limit (`413 text_too_long`).
- **Not yet:** streamed audio (the first sentence playing while the rest is made), which belongs on `/v1/listen` (AGENTS.md: one streaming route); answers written for listening; and a local Mac server.

**Checked** on one H100 NVL GPU with vLLM and vLLM-Omni 0.34.0 (Qwen3-ASR-1.7B, Qwen3-4B-Instruct-2507 and Qwen3-TTS on the same card): 12 spoken requests (8 English, 4 Chinese), 3 rounds each, through `/v1/dictate` in respond mode and then `/v1/speak` with the result's `language`. All 36 answers came back as 24 kHz mono WAV. Whisper large-v3, set to the answer's language, heard every Chinese answer (12 clips, CER 0) and every English answer of a sentence or more (9 clips, WER 0) as written, after its text normalization. With the client on the same machine, answers under 5 s of speech were whole 283 ms after the request at the median (p95 445 ms); synthesis ran at 0.10 of real time (p95 0.14).

**Known limit:** very short answers, mostly ones with numbers or symbols, are often misread: "210 minutes" and "212°F" in 3 of 3 rounds (once as 6 s of unrelated Chinese), "Nyx" and "Bonjour" in 1 of 3. Neither the language hint nor another of the model's voices fixed this: across 5 voices, with and without the hint, the best was 10 of 15 short English clips heard as written, and the short Chinese answer "一小时有3600秒" was misread in 3 of the 10 settings. Answers written to be heard are a follow-up.

## Planned: the director

Expressive TTS: an LLM acts as director and plans tone and emotion, with a reward model closing the loop. Known pain points: voice drift on long text, unstable rewards, and moving an offline workflow to low-latency online use. Planned for the Speak milestone.
