"""Microphone capture with the show's own sound removed.

Two streams are recorded: the microphone, and what the PC is playing (WASAPI loopback).
What the PC played is later transcribed too, so words that came from the show are ignored
(see speech.understand). Both stay in memory for a few seconds and are never saved.
"""

import logging
import math
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np
import pyaudiowpatch as pa
from faster_whisper.vad import VadOptions, get_speech_timestamps

log = logging.getLogger(__name__)

RATE = 16000
FRAME = RATE // 100  # 10 ms
KEEP = RATE * 12
# A wireless headset that is switched off still delivers faint noise (level around 1 of 32768).
# A working laptop microphone can be nearly as quiet, because its driver filters out silence.
# So a faint signal only means "prefer another one", and just total silence means "broken".
FAINT = 3.0
BUILT_IN = re.compile(r"realtek|array|internal|built-?in|webcam|camera", re.I)
NO_MICROPHONE = re.compile(r"stereo mix|virtual|cable|voicemeeter", re.I)


@dataclass
class Utterance:
    mic: np.ndarray  # float32, 16 kHz, echo removed
    playing: np.ndarray  # what the PC was playing at that moment


def microphones() -> list[str]:
    """Names of the microphones Windows offers."""
    audio = pa.PyAudio()
    try:
        wasapi = audio.get_host_api_info_by_type(pa.paWASAPI)["index"]
        devices = [audio.get_device_info_by_index(i) for i in range(audio.get_device_count())]
        return sorted({
            d["name"] for d in devices
            if d["hostApi"] == wasapi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice")
        })  # fmt: skip
    finally:
        audio.terminate()


def rank(name: str, wanted: str = "auto") -> int:
    """Lower is better: the one asked for, then a headset or desk mic, then the laptop's own."""
    if wanted != "auto" and wanted.lower() in name.lower():
        return 0
    if NO_MICROPHONE.search(name):
        return 3
    return 2 if BUILT_IN.search(name) else 1


def quietest_choice(levels: dict[str, float]) -> str | None:
    """Which of several faint microphones to trust: the laptop's own cannot be switched off."""
    alive = [name for name, value in levels.items() if value > 0 and rank(name) < 3]
    return max(alive, key=lambda name: (rank(name), levels[name]), default=None)


class Resampler:
    """Any device rate to 16 kHz: a windowed-sinc low-pass filter, then picking samples."""

    TAPS = 96

    def __init__(self, rate: int):
        self.step = rate / RATE
        cutoff = 0.45 / self.step  # just under the new Nyquist frequency, in input cycles/sample
        n = np.arange(self.TAPS) - (self.TAPS - 1) / 2
        taps = 2 * cutoff * np.sinc(2 * cutoff * n) * np.blackman(self.TAPS)
        self.taps = (taps / taps.sum()).astype(np.float32)
        self.history = np.zeros(self.TAPS - 1, np.float32)
        self.next = 0.0  # where the next output sample falls, counted in filtered input samples

    def push(self, samples: np.ndarray) -> np.ndarray:
        joined = np.concatenate([self.history, samples.astype(np.float32)])
        filtered = np.convolve(joined, self.taps, mode="valid")  # one value per new input sample
        self.history = joined[len(joined) - (self.TAPS - 1) :]
        picks = np.arange(self.next, len(filtered), self.step)
        self.next = (picks[-1] + self.step - len(filtered)) if len(picks) else self.next - len(filtered)
        out = np.interp(picks, np.arange(len(filtered)), filtered) if len(picks) else np.zeros(0)
        return np.clip(np.round(out), -32768, 32767).astype(np.int16)


class _Stream:
    """One WASAPI input, delivered as 16 kHz mono 10 ms frames."""

    def __init__(self, audio: pa.PyAudio, device: dict):
        self.name = device["name"]
        self.frames: deque[np.ndarray] = deque(maxlen=200)
        self.last = time.monotonic()
        self.level = 0.0
        self.channels = int(device["maxInputChannels"])
        rate = int(device["defaultSampleRate"])
        self._resampler = None if rate == RATE else Resampler(rate)
        self._rest = np.empty(0, np.int16)
        self._stream = audio.open(
            format=pa.paInt16, channels=self.channels, rate=rate, input=True,
            input_device_index=device["index"], frames_per_buffer=rate // 100,
            stream_callback=self._on_audio,
        )  # fmt: skip
        self._rate = rate

    def _on_audio(self, data, _count, _time, _status):
        try:
            samples = np.frombuffer(data, np.int16).reshape(-1, self.channels)
            mono = samples.mean(axis=1).astype(np.int16) if self.channels > 1 else samples[:, 0]
            parts = [self._rest]
            parts.append(mono if self._resampler is None else self._resampler.push(mono))
            joined = np.concatenate(parts)
            whole = len(joined) // FRAME * FRAME
            for start in range(0, whole, FRAME):
                self.frames.append(joined[start : start + FRAME].copy())
            self._rest = joined[whole:].copy()
            self.last = time.monotonic()
        except Exception:  # an exception here would silently kill PortAudio's thread
            log.exception("audio callback")
        return None, pa.paContinue

    def measure(self, seconds: float) -> float:
        time.sleep(seconds)
        frames = list(self.frames)
        self.level = level(np.concatenate(frames)) if frames else 0.0
        return self.level

    def close(self) -> None:
        try:
            self._stream.close()
        except OSError:
            pass


def level(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) if len(samples) else 0.0


@dataclass
class Room:
    activity: float  # share of the minute with sound in the room, apart from the show
    breath: float  # strength of a slow regular rhythm (breathing, snoring), 0 to 1


def periodicity(envelope: np.ndarray, rate: float = 10.0) -> float:
    """How strongly a loudness curve repeats every 2 to 6 seconds, as breathing and snoring do."""
    if len(envelope) < 30 * rate:
        return 0.0
    x = envelope - envelope.mean()
    if x.std() < 2.0:
        return 0.0  # nothing but silence
    ac = np.correlate(x, x, "full")[len(x) - 1 :]
    ac /= ac[0]
    return float(max(0.0, ac[int(2 * rate) : int(6 * rate) + 1].max()))


class RoomMeter:
    """Sounds in the room apart from the show, as two numbers a minute. The sound itself is not kept.

    The microphone also hears the speakers. How much of the show leaks in is estimated from loud
    moments of the show; what remains is the room: you moving, talking, breathing or snoring.
    """

    BLOCK = 10  # frames (10 ms each) per point of the loudness curve

    def __init__(self):
        self.lock = threading.Lock()
        self.leak = 0.0
        self.ratios: deque[float] = deque(maxlen=3000)
        self.lows: deque[float] = deque(maxlen=300)  # quietest moments of the last 30 s
        self.curve: deque[float] = deque(maxlen=600)  # the last minute, at 10 points a second
        self.block: list[float] = []
        self.floor = 30.0
        self.frames = self.active = 0

    def add(self, mic: np.ndarray, show: np.ndarray) -> None:
        m, s = level(mic), level(show)
        if s > 100:
            self.ratios.append(m / s)
        rest = math.sqrt(max(0.0, m * m - (self.leak * s) ** 2))
        self.block.append(rest)
        with self.lock:
            self.frames += 1
            if rest > max(3 * self.floor, 60, 0.5 * self.leak * s):  # louder than the noise and the show's leak
                self.active += 1
        if len(self.block) == self.BLOCK:
            with self.lock:
                self.curve.append(float(np.mean(self.block)))
                self.lows.append(min(self.block))
            self.block = []
            if len(self.lows) % 10 == 0:
                self.floor = max(5.0, float(np.percentile(self.lows, 20)))
                if len(self.ratios) >= 50:
                    self.leak = float(np.percentile(self.ratios, 30))

    def take(self) -> Room | None:
        """The minute since the last call, or None if too little of it was heard."""
        with self.lock:
            frames, active, curve = self.frames, self.active, np.array(self.curve)
            self.frames = self.active = 0
        if frames < 3000:  # under 30 seconds
            return None
        return Room(round(active / frames, 4), round(periodicity(curve), 3))


class Segmenter:
    """Cuts a running recording into things that were said."""

    OPTIONS = VadOptions(threshold=0.5, min_speech_duration_ms=120, min_silence_duration_ms=400, speech_pad_ms=200)
    LONGEST = 7 * RATE

    def __init__(self):
        self.mic = np.zeros(0, np.int16)
        self.playing = np.zeros(0, np.int16)
        self.offset = 0  # absolute position of the first sample kept
        self.done = 0  # absolute position up to which speech was handed on

    def add(self, mic: np.ndarray, playing: np.ndarray) -> list[Utterance]:
        self.mic = np.concatenate([self.mic, mic])
        self.playing = np.concatenate([self.playing, playing])
        if (extra := len(self.mic) - KEEP) > 0:
            self.mic, self.playing = self.mic[extra:], self.playing[extra:]
            self.offset += extra
        start = max(0, self.done - self.offset)
        window = self.mic[start:].astype(np.float32) / 32768
        if len(window) < RATE // 4 or level(self.mic[start:]) < 4:
            return []
        found = []
        for part in get_speech_timestamps(window, self.OPTIONS):
            begin, end = start + part["start"], start + part["end"]
            finished = len(self.mic) - end > RATE * 0.4
            if not finished and end - begin < self.LONGEST:
                break  # still talking
            wide = slice(max(0, begin - RATE // 2), end + RATE // 2)
            found.append(Utterance(
                self.mic[begin:end].astype(np.float32) / 32768,
                self.playing[wide].astype(np.float32) / 32768,
            ))  # fmt: skip
            self.done = self.offset + end
        return found


class Listener:
    """Keeps the best working microphone open while on duty."""

    def __init__(self, on_utterance, wanted=lambda: "auto"):
        self.on_utterance = on_utterance
        self.wanted = wanted
        self.active = False
        self.microphone = ""
        self.level = 0.0  # 0 to 1, for the microphone test
        self._healthy = False
        self._heard_at = 0.0
        self._refresh = threading.Event()
        self._wake = threading.Event()
        self.room = RoomMeter()
        threading.Thread(target=self._run, daemon=True, name="listener").start()

    @property
    def ok(self) -> bool:
        return self.active and self._healthy and time.monotonic() - self._heard_at < 3

    def start(self) -> None:
        self.active = True
        self._wake.set()

    def stop(self) -> None:
        self.active = False

    def refresh(self) -> None:
        """Look again for the best device: a headset may have been put on or taken off."""
        self._refresh.set()

    def take_minute(self) -> Room | None:
        """Sounds in the room since the last call; None when the microphone isn't working."""
        room = self.room.take()
        return room if self.ok else None

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            while self.active:
                self._refresh.clear()
                try:
                    self._listen()
                except Exception:
                    log.exception("listening failed")
                    self._healthy = False
                if self.active and not self._refresh.is_set():
                    self._refresh.wait(5)
            self._healthy = False

    def _listen(self) -> None:
        # PortAudio only notices device changes when it is started afresh.
        audio = pa.PyAudio()
        mic = loop = None
        try:
            mic = self._open_microphone(audio)
            if mic is None:
                self._healthy = False
                return
            try:
                loop = _Stream(audio, audio.get_default_wasapi_loopback())
            except (OSError, LookupError) as error:
                log.warning("cannot hear what the PC is playing: %s", error)
            if mic.name != self.microphone:
                log.info("listening with %s", mic.name)
            self.microphone = mic.name
            self._healthy = True
            self._pump(mic, loop)
        finally:
            for stream in (mic, loop):
                if stream:
                    stream.close()
            audio.terminate()

    def _open_microphone(self, audio: pa.PyAudio) -> _Stream | None:
        wasapi = audio.get_host_api_info_by_type(pa.paWASAPI)["index"]
        devices = [audio.get_device_info_by_index(i) for i in range(audio.get_device_count())]
        devices = [
            d for d in devices
            if d["hostApi"] == wasapi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice")
        ]  # fmt: skip
        levels = {}
        for device in sorted(devices, key=lambda d: rank(d["name"], self.wanted())):
            try:
                stream = _Stream(audio, device)
            except OSError as error:
                log.warning("cannot open %s: %s", device["name"], error)
                continue
            if stream.measure(0.7) >= FAINT:
                return stream
            stream.close()
            levels[device["name"]] = (stream.level, device)
        chosen = quietest_choice({name: found[0] for name, found in levels.items()})
        return _Stream(audio, levels[chosen][1]) if chosen else None

    def _pump(self, mic: _Stream, loop: _Stream | None) -> None:
        segments = Segmenter()
        silence = np.zeros(FRAME, np.int16)
        mic.frames.clear()
        if loop:
            loop.frames.clear()
        clean, playing = [], []
        quiet_since = time.monotonic()
        while self.active and not self._refresh.is_set():
            now = time.monotonic()
            if now - mic.last > 2:
                raise OSError(f"{mic.name} stopped delivering sound")
            if not mic.frames:
                time.sleep(0.01)
                continue
            while loop and len(loop.frames) > len(mic.frames) + 10:
                loop.frames.popleft()  # the two devices' clocks drift apart
            raw = mic.frames.popleft()
            out = loop.frames.popleft() if loop and loop.frames else silence
            self.room.add(raw, out)
            clean.append(raw)
            playing.append(out)
            self._heard_at = now
            self.level = 0.8 * self.level + 0.2 * min(1.0, level(raw) / 3000)
            if raw.any():
                quiet_since = now
            elif now - quiet_since > 10:
                self._healthy = False
                return  # muted or switched off: choose again
            if len(clean) >= 40:
                for utterance in segments.add(np.concatenate(clean), np.concatenate(playing)):
                    self.on_utterance(utterance)
                clean, playing = [], []
