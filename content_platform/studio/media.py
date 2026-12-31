"""Shared PNG metadata, font cache, concurrent edge-tts, and pooled Playwright BrowserWorker."""

from __future__ import annotations

import asyncio
import atexit
import inspect
import os
import queue
import random
import shutil
import struct
import subprocess
import threading
import wave
import zlib
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import aclosing, asynccontextmanager
from pathlib import Path
from typing import Any

from .gates import AIComplianceGate
from .runtime import get_logger

_LOG = get_logger("studio.media")
_TTS_ATTEMPT_SECONDS = 18
# Leave room for a cancelled to_thread(ffprobe) call to finish its 10 s subprocess timeout.
_TTS_BATCH_SECONDS = 96
_TTS_RETRY_DELAY = 0.4
_TTS_SLOTS = threading.BoundedSemaphore(2)
_TTS_LOCK = threading.Lock()
_TTS_WAITERS: deque[Future] = deque()


@asynccontextmanager
async def _tts_slot():
    """FIFO handoff across independent event loops. Never leave a blocking acquire in a worker."""
    ticket = Future()
    with _TTS_LOCK:
        if _TTS_SLOTS.acquire(blocking=False):
            ticket.set_result(None)
        else:
            _TTS_WAITERS.append(ticket)
    try:
        # Cancellation can race a grant on another thread. Only the lock decides
        # whether to remove a pending ticket or pass an already granted slot on.
        await asyncio.shield(asyncio.wrap_future(ticket))
        yield
    finally:
        with _TTS_LOCK:
            if not ticket.done():
                _TTS_WAITERS.remove(ticket)
            elif _TTS_WAITERS:
                _TTS_WAITERS.popleft().set_result(None)
            else:
                _TTS_SLOTS.release()


def _tts_error(exc, phase):
    """Expose a bounded code, never provider messages, URLs or narration."""
    status = getattr(exc, "status", None)
    if type(status) is int and 400 <= status < 600:
        return f"tts_http_{status}"
    if type(exc).__name__ == "ConnectionTimeoutError":
        return "tts_connect_timeout"
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
        return f"tts_{phase}_timeout"
    if phase == "probe":
        return "tts_probe_failed"
    if type(exc).__name__ == "ConnectionClosedBeforeAudio":
        return "tts_closed_before_audio"
    if type(exc).__name__ == "NoAudioReceived" or phase == "empty":
        return "tts_no_audio"
    return "tts_stream_failed"


def _tts_backoff(attempt):
    return _TTS_RETRY_DELAY * (2 ** (attempt - 1)) * random.uniform(0.8, 1.2)


_CJK_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
)
_CACHED_FONT_PATH: str | None = None
_FONT_CHECKED = False


def find_cjk_font_path() -> str | None:
    global _CACHED_FONT_PATH, _FONT_CHECKED
    if not _FONT_CHECKED:
        _CACHED_FONT_PATH = next((p for p in _CJK_FONT_CANDIDATES if Path(p).is_file()), None)
        _FONT_CHECKED = True
    return _CACHED_FONT_PATH


def load_cjk_font(size: int) -> Any:
    from PIL import ImageFont  # type: ignore[import-not-found]

    fp = find_cjk_font_path()
    return ImageFont.truetype(fp, size) if fp else ImageFont.load_default()


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def inject_png_text_metadata(png_bytes: bytes, metadata: dict[str, str]) -> bytes:
    """Insert PNG tEXt metadata chunks safely before IEND without altering pixels."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not png_bytes.startswith(sig):
        raise ValueError("invalid PNG bytes")
    pos = len(sig)
    out = bytearray(sig)
    inserted = False
    text_chunks = b"".join(
        _png_chunk(b"tEXt", k.encode("latin-1", "replace") + b"\x00" + str(v).encode("latin-1", "replace"))
        for k, v in metadata.items()
    )
    while pos + 8 <= len(png_bytes):
        length, ctype = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        end = pos + 12 + length
        if end > len(png_bytes):
            break
        chunk = png_bytes[pos:end]
        if ctype == b"IEND" and not inserted:
            out.extend(text_chunks)
            inserted = True
        out.extend(chunk)
        pos = end
    if not inserted:
        out.extend(text_chunks)
    return bytes(out)


def encode_solid_png(width: int, height: int, rgb: tuple[int, int, int], metadata: dict[str, str]) -> bytes:
    """Pure-stdlib valid PNG fallback encoder."""
    r, g, b = rgb
    row = b"\x00" + bytes((r, g, b)) * width
    compressed = zlib.compress(row * height, level=6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")
    return inject_png_text_metadata(raw, metadata)


_BROWSER_LOCK = threading.Lock()
_BROWSER_QUEUE: queue.Queue[tuple[Callable[[Any], Any], queue.Queue[tuple[bool, Any]]] | None] | None = None
_BROWSER_THREAD: threading.Thread | None = None


from . import control


def _browser_worker_loop(q: queue.Queue[Any], idle_timeout_s: float = 180.0) -> None:
    pw_ctx = None
    browser = None
    while True:
        try:
            item = q.get(timeout=idle_timeout_s)
        except queue.Empty:
            break
        if item is None:
            break
        fn, reply_q = item
        try:
            if browser is None or not browser.is_connected():
                from playwright.sync_api import sync_playwright

                pw_ctx = sync_playwright().start()
                browser = pw_ctx.chromium.launch(headless=True, args=["--no-sandbox"])
            res = fn(browser)
            reply_q.put((True, res))
        except (Exception, control.Cancelled) as exc:
            reply_q.put((False, exc))
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
                browser = None
            if pw_ctx is not None:
                try:
                    pw_ctx.stop()
                except Exception:
                    pass
                pw_ctx = None
    if browser is not None:
        try:
            browser.close()
        except Exception:
            pass
    if pw_ctx is not None:
        try:
            pw_ctx.stop()
        except Exception:
            pass


def run_in_browser(fn: Callable[[Any], Any], *, timeout: float = 120.0) -> Any:
    """Execute Playwright work on the single dedicated Chromium daemon thread (prevents cross-thread OOM)."""
    global _BROWSER_QUEUE, _BROWSER_THREAD
    with _BROWSER_LOCK:
        if _BROWSER_THREAD is None or not _BROWSER_THREAD.is_alive() or _BROWSER_QUEUE is None:
            _BROWSER_QUEUE = queue.Queue()
            _BROWSER_THREAD = threading.Thread(
                target=_browser_worker_loop,
                args=(_BROWSER_QUEUE,),
                name="StudioBrowserWorker",
                daemon=True,
            )
            _BROWSER_THREAD.start()
        q = _BROWSER_QUEUE
    reply_q: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
    expired = threading.Event()
    q.put((control.guard_browser(fn, expired), reply_q))
    try:
        ok, val = reply_q.get(timeout=timeout)
    except queue.Empty:
        expired.set()
        raise
    if not ok:
        raise val
    return val


def shutdown_browser_worker() -> None:
    global _BROWSER_QUEUE, _BROWSER_THREAD
    with _BROWSER_LOCK:
        q = _BROWSER_QUEUE
        th = _BROWSER_THREAD
        _BROWSER_QUEUE = None
        _BROWSER_THREAD = None
    if q is not None:
        q.put(None)
    if th is not None and th.is_alive():
        th.join(timeout=3.0)


atexit.register(shutdown_browser_worker)


def render_html_batch(items: list[tuple[str, int, int, int]]) -> list[bytes]:
    """Render `(html, width, height, scale)` specs in one pooled browser session."""
    if not items:
        return []

    def _job(browser: Any) -> list[bytes]:
        outputs: list[bytes] = []
        pages_by_vp: dict[tuple[int, int, int], Any] = {}
        try:
            for html_str, w, h, scale in items:
                key = (w, h, scale)
                page = pages_by_vp.get(key)
                if page is None:
                    page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
                    pages_by_vp[key] = page
                page.set_content(html_str, wait_until="load")
                outputs.append(page.screenshot(type="png"))
        finally:
            for p in pages_by_vp.values():
                try:
                    p.close()
                except Exception:
                    pass
        return outputs

    return run_in_browser(_job)


def write_silent_wav(path: Path, duration_s: float = 4.0, sample_rate: int = 16000) -> None:
    n_frames = int(max(1.0, duration_s) * sample_rate)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)


def probe_duration(media_path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not media_path.is_file():
        return 0.0
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(media_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    try:
        return float((proc.stdout or "").strip())
    except ValueError:
        return 0.0


def synthesize_tts_segments(
    segments: list[tuple[str, str, float]],
    out_audio: Path,
    *,
    use_edge_tts: bool = True,
    loudnorm: bool = False,
    ai_tag: str = "",
    keep_segments: bool = False,
    rate: str = "+0%",
    prosody: list[dict[str, Any]] | None = None,
    segment_cache=None,
    budget_s: float | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Synthesize `(text, voice, default_dur_s)` segments concurrently via edge-tts or fallback to WAV."""
    out_audio.parent.mkdir(parents=True, exist_ok=True)
    keep_files = False
    err = "offline_stub_requested"
    issue = {}
    if use_edge_tts:
        seg_files: list[Path] = [out_audio.parent / f"_{out_audio.stem}_seg_{i:02d}.mp3" for i in range(1, len(segments) + 1)]
        list_file = out_audio.parent / f"_{out_audio.stem}_concat.txt"
        try:
            import edge_tts  # type: ignore[import-not-found]

            marks: list[list[tuple[float, str]]] = [[] for _ in segments]

            decoded = [b""] * len(segments)
            if keep_segments and prosody:
                from .voice import decode_segment

            async def _gen_all() -> list[float]:
                # Bound each account's outstanding requests so later accounts
                # need not wait behind an entire storyboard or long podcast.
                local = asyncio.Semaphore(2)

                # Own the retry loop. The SDK otherwise sleeps and reconnects while
                # holding the global slot, starving the other segments.
                supported = inspect.signature(edge_tts.Communicate).parameters
                options = {k: v for k, v in {"max_retries": 0, "connect_timeout": 8, "receive_timeout": 12}.items()
                           if k in supported}

                if "rate" in supported:
                    options["rate"] = rate
                if "boundary" in supported and keep_segments:
                    options["boundary"] = "WordBoundary"
                if "proxy" in supported:
                    proxy = (
                        os.environ.get("EDGE_TTS_PROXY")
                        or os.environ.get("HTTPS_PROXY")
                        or os.environ.get("https_proxy")
                        or os.environ.get("HTTP_PROXY")
                        or os.environ.get("http_proxy")
                        or ""
                    ).strip()
                    if proxy:
                        options["proxy"] = proxy

                async def _stream(idx: int, txt: str, voice: str, default_dur: float) -> float:
                    seg_mp3 = seg_files[idx]
                    stream_options = options.copy()
                    if prosody:
                        stream_options.update({k: v for k, v in prosody[idx].items()
                                               if k in ("pitch", "rate") and k in supported})
                    comm = edge_tts.Communicate(txt, voice=voice, **stream_options)
                    marks[idx].clear()
                    est_dur = default_dur
                    with seg_mp3.open("wb") as fh:
                        async with aclosing(comm.stream()) as stream:
                            async for chunk in stream:
                                if chunk["type"] == "audio":
                                    fh.write(chunk["data"])
                                elif chunk["type"] == "WordBoundary":
                                    off = float(chunk.get("offset") or 0) / 10_000_000.0
                                    dur = float(chunk.get("duration") or 0) / 10_000_000.0
                                    marks[idx].append((off, str(chunk.get("text") or "")))
                                    est_dur = max(est_dur, off + dur + 0.18)
                    return est_dur

                async def _one(idx: int, txt: str, voice: str, default_dur: float) -> float:
                    # The batch deadline always covers queueing and backoff. Only
                    # failures before the first byte may use the spare connection budget.
                    if keep_segments and prosody and segment_cache is not None:
                        control.check()
                        cached = segment_cache.read(idx)
                        if cached:
                            words, raw = cached
                            seg_files[idx].write_bytes(raw)
                            try:
                                decoded[idx] = await asyncio.to_thread(decode_segment, seg_files[idx])
                            except (OSError, ValueError, subprocess.SubprocessError):
                                seg_files[idx].unlink(missing_ok=True)
                            else:
                                marks[idx] = words
                                segment_cache.hits[idx] = True
                                return len(decoded[idx]) / 48_000
                    before_audio_only = True
                    for attempt in range(1, 7):
                        phase = "stream"
                        try:
                            # Queueing counts against the take, never against a stream attempt.
                            async with local, _tts_slot():
                                await asyncio.to_thread(control.check)
                                async with asyncio.timeout(_TTS_ATTEMPT_SECONDS) as clock:
                                    if segment_cache is not None:
                                        segment_cache.attempts[idx] += 1
                                    est_dur = await _stream(idx, txt, voice, default_dur)
                            if not seg_files[idx].stat().st_size:
                                phase = "empty"
                                raise ValueError("empty speech segment")
                            phase = "probe"
                            # Local probes share the attempt deadline but no network slot.
                            async with asyncio.timeout_at(clock.when()):
                                probed = await asyncio.to_thread(probe_duration, seg_files[idx])
                                if keep_segments and prosody and probed > 0:
                                    decoded[idx] = await asyncio.to_thread(decode_segment, seg_files[idx])
                            if keep_segments and probed <= 0:
                                raise ValueError("empty or unreadable speech segment")
                            if keep_segments and prosody and segment_cache is not None:
                                control.check()
                                segment_cache.save(idx, marks[idx], seg_files[idx])
                            return (probed or est_dur) if keep_segments else round(max(2.2, probed or est_dur), 2)
                        except Exception as exc:
                            segment = seg_files[idx]
                            empty = not segment.exists() or not segment.stat().st_size
                            segment.unlink(missing_ok=True)
                            code = _tts_error(exc, phase)
                            before_audio_only = (before_audio_only and empty and phase == "stream"
                                                 and code in {"tts_closed_before_audio", "tts_connect_timeout", "tts_stream_timeout"})
                            limit = 6 if before_audio_only else 3
                            _LOG.warning("Speech segment %d attempt %d failed (%s)", idx + 1, attempt, code)
                            if attempt >= limit:
                                if not issue:
                                    issue.update(error=code, scene=idx + 1, attempt=attempt)
                                raise
                            await asyncio.sleep(_tts_backoff(attempt))

                tasks = [asyncio.create_task(_one(i, *part)) for i, part in enumerate(segments)]
                group = asyncio.gather(*tasks)
                budget = asyncio.timeout(_TTS_BATCH_SECONDS if budget_s is None
                                         else min(_TTS_BATCH_SECONDS, budget_s))
                try:
                    async with budget:
                        while not group.done():
                            await asyncio.wait([group], timeout=0.25)
                            if not group.done():
                                await asyncio.to_thread(control.check)
                        return group.result()
                except TimeoutError:
                    if budget.expired():
                        issue.update(error="tts_batch_timeout")
                    raise
                finally:
                    # gather does not cancel siblings when a single segment fails.
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(group, *tasks, return_exceptions=True)

            durations = asyncio.run(_gen_all())
            if keep_segments and prosody:
                from .voice import compact_edge
                return compact_edge(segments, marks, seg_files, decoded, prosody)
            cues: list[dict[str, Any]] = []
            cursor = 0.0
            for (txt, _, _), dur in zip(segments, durations):
                cues.append({"start": cursor, "end": cursor + dur, "text": txt, "duration_s": dur})
                cursor += dur
            if keep_segments:
                for cue, words in zip(cues, marks):
                    cue["words"] = words
                # The video graph joins these inputs and exports its editable audio in the same run.
                keep_files = True
                return {"ok": True, "engine": "edge-tts-concurrent", "segments": [str(f) for f in seg_files]}, cues
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg and all(p.is_file() and p.stat().st_size > 0 for p in seg_files):
                list_file.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_files) + "\n", encoding="utf-8")
                cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file)]
                if loudnorm:
                    cmd.extend(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"])
                cmd.extend(["-c:a", "libmp3lame", "-q:a", "3"])
                if ai_tag:
                    cmd.extend(AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag=ai_tag))
                cmd.append(str(out_audio))
                proc = subprocess.run(cmd, capture_output=True, timeout=90, check=False)
                if proc.returncode == 0 and out_audio.is_file():
                    return {"ok": True, "engine": "edge-tts-concurrent", "path": str(out_audio)}, cues
            err = "edge_tts_concat_failed"
            issue.update(error="tts_concat_failed")
        except Exception as exc:
            issue.setdefault("error", "tts_unavailable")
            _LOG.warning("edge-tts degraded to WAV fallback: %s", issue["error"])
            err = f"edge_tts_fallback:{issue['error']}"
        finally:
            if not keep_files:
                for p in seg_files:
                    p.unlink(missing_ok=True)
            list_file.unlink(missing_ok=True)

    cues_fb: list[dict[str, Any]] = []
    t = 0.0
    for txt, _, dur in segments:
        d = float(dur or 3.0)
        cues_fb.append({"start": t, "end": t + d, "text": txt, "duration_s": d})
        t += d
    wav_path = out_audio.with_suffix(".wav")
    write_silent_wav(wav_path, duration_s=max(2.0, t))
    result = {"ok": True, "engine": "silent_wav_fallback", "note": err, "path": str(wav_path)}
    if issue:
        result["tts_issue"] = issue
    return result, cues_fb
