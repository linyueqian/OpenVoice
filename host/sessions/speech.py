"""Speech output, a Labs feature until the Speak milestone: text in, a WAV out, from an OpenAI-compatible
/v1/audio/speech server such as vLLM-Omni serving Qwen3-TTS (docs/subsystems/tts-director.md)."""
import asyncio

MAX_SECONDS = 120  # the whole call; 2000 characters of English took 16 s on one H100 GPU
MAX_BYTES = 32 * 1024 * 1024  # about 11 minutes of 24 kHz 16-bit mono, far past 2000 characters of speech
# BCP-47 language -> the `language` vLLM-Omni takes for Qwen3-TTS; without it the model guesses from the text.
# Other languages go without a hint.
LANGUAGES = dict(en="English", zh="Chinese", ja="Japanese", ko="Korean", de="German", fr="French", ru="Russian",
                 pt="Portuguese", es="Spanish", it="Italian")


class SpeechFailed(Exception):
    """The speech server answered, but not with whole, usable audio."""


class TooLong(Exception):
    """The model stopped at its length limit: the speech for this text is longer than one call makes."""


def has_audio(wav):
    """A RIFF/WAVE file with a format chunk, then a data chunk that holds audio and fits in the file. Reads only the
    chunk headers, so any encoding passes."""
    if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        return False
    at, fmt = 12, False
    while at + 8 <= len(wav):
        kind, size = wav[at:at + 4], int.from_bytes(wav[at + 4:at + 8], "little")
        if kind == b"data":
            # A writer that streams can't know the size and writes 0xFFFFFFFF: the rest of the file is the audio.
            return fmt and len(wav) > at + 8 and (size == 0xFFFFFFFF or 0 < size <= len(wav) - at - 8)
        fmt = fmt or kind == b"fmt "
        at += 8 + size + size % 2  # chunks are padded to an even length
    return False


async def synthesize(client, url, model, text, voice="", language="auto"):
    """WAV bytes for `text`. Raises httpx.RequestError or TimeoutError when the server can't be reached or doesn't
    finish in MAX_SECONDS, TooLong when the model stopped at its length limit, SpeechFailed otherwise."""
    body = dict(model=model, input=text, response_format="wav")
    if voice:
        body["voice"] = voice
    if name := LANGUAGES.get(language.split("-")[0].lower()):
        body["language"] = name
    audio = bytearray()
    # The server sends nothing until the whole clip is made, so the read waits as long as the call may take.
    async with asyncio.timeout(MAX_SECONDS), client.stream(
            "POST", url + "/v1/audio/speech", json=body, headers={"Accept-Encoding": "identity"},
            timeout=MAX_SECONDS) as r:
        if r.status_code != 200:
            raise SpeechFailed(f"HTTP {r.status_code}")
        # vLLM-Omni says when the model stopped at its length limit (about 230 s of speech with its stock config, so
        # 2000 Chinese characters): an answer read in part is not returned, and the same text would stop again.
        if r.headers.get("x-audio-truncated") == "true":
            raise TooLong
        # Never decompressed: a compressed reply could grow past MAX_BYTES in memory before the check.
        if r.headers.get("content-encoding", "identity").lower() != "identity":
            raise SpeechFailed("compressed")
        async for chunk in r.aiter_bytes():
            if len(audio) + len(chunk) > MAX_BYTES:
                raise SpeechFailed("too long")
            audio += chunk
    # A JSON error sent with status 200, or a clip with no samples, is not audio.
    if not has_audio(audio):
        raise SpeechFailed("no audio")
    return bytes(audio)
