"""Whisper on this machine. Nothing is sent anywhere; after install it never goes online."""

import logging
import multiprocessing
import os
import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import intents
from .config import HOME

log = logging.getLogger(__name__)

GPU_MODEL, CPU_MODEL = "large-v3-turbo", "small.en"


def has_gpu() -> bool:
    _add_cuda_libraries()
    import ctranslate2

    try:
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _add_cuda_libraries() -> None:
    """The CUDA libraries come from pip, so Windows has to be told where they are."""
    for name in ("cublas", "cudnn"):
        folder = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia" / name / "bin"
        if folder.is_dir() and str(folder) not in os.environ["PATH"]:
            os.add_dll_directory(str(folder))
            os.environ["PATH"] = f"{folder};{os.environ['PATH']}"


def model_folder() -> Path:
    return HOME / "models" / (GPU_MODEL if has_gpu() else CPU_MODEL)


def download() -> Path:
    from faster_whisper.utils import download_model

    folder = model_folder()
    if not (folder / "model.bin").exists():
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        download_model(folder.name, output_dir=str(folder))
    return folder


class Transcriber:
    def __init__(self):
        from faster_whisper import WhisperModel

        folder = model_folder()
        if not (folder / "model.bin").exists():
            raise FileNotFoundError(f"speech model missing: {folder}")
        gpu = has_gpu()
        self.model = WhisperModel(
            str(folder), device="cuda" if gpu else "cpu",
            compute_type="int8_float16" if gpu else "int8", local_files_only=True,
        )  # fmt: skip
        self.text(np.zeros(16000, np.float32))  # the first run is slow

    def text(self, audio: np.ndarray) -> tuple[str, bool, float]:
        """What was said, whether Whisper was confident about it, and how clear it was (log-probability)."""
        padded = np.pad(audio, 4000)
        segments, _ = self.model.transcribe(
            padded, language="en", beam_size=5, condition_on_previous_text=False,
            without_timestamps=True, temperature=0.0,
        )  # fmt: skip
        segments = list(segments)
        said = " ".join(s.text.strip() for s in segments).strip()
        sure = bool(segments) and all(s.avg_logprob > -0.9 and s.no_speech_prob < 0.6 for s in segments)
        clarity = min((s.avg_logprob for s in segments), default=-2.0)
        return said, sure, float(clarity)


def loudness(audio: np.ndarray) -> float:
    """dB below full scale."""
    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0
    return round(20 * np.log10(max(rms, 1e-5)), 1)


def understand(transcriber, utterance) -> tuple[intents.Intent | None, str, dict]:
    """The intent behind an utterance, or None if it was noise or came from the show.

    Also how it was said, for telling a drowsy answer from an alert one: loudness and clarity.
    """
    said, sure, clarity = transcriber.text(utterance.mic)
    info = {"level": loudness(utterance.mic), "confidence": round(clarity, 3), "seconds": round(len(utterance.mic) / 16000, 2)}
    intent = intents.parse(said)
    if intent is None:
        return None, said, info
    if not sure:
        intent = intents.Intent(intents.UNCLEAR)
    if len(utterance.playing) and float(np.abs(utterance.playing).max()) > 0.003:
        playing, _, _ = transcriber.text(utterance.playing)
        # The microphone also hears the show. Judge only the words the show did not say.
        mine = intents.own_words(said, playing)
        intent = intents.parse(mine)
        if intent is None:
            return None, said, info
        if intent.kind == intents.UNCLEAR and (not sure or intents.normalise(playing)):
            return None, said, info  # remains of the show, not a mumbled answer
    return intent, said, info


def _work(jobs, results) -> None:
    """The speech process: load the model, then answer until told to stop or the app is gone."""
    app = multiprocessing.parent_process()
    try:
        transcriber = Transcriber()
        results.put(("ready", None))
        while app.is_alive():
            try:
                utterance = jobs.get(timeout=5)
            except queue.Empty:
                continue
            results.put(("intent", understand(transcriber, utterance)))
    except Exception as error:
        results.put(("failed", f"{type(error).__name__}: {error}"))


class Ears:
    """Recognition in a process of its own.

    Loading the model would otherwise freeze the app for seconds, and ending the process is
    the one sure way to give all the GPU memory back when going off duty.
    """

    def __init__(self, on_intent):
        self.on_intent = on_intent
        self.ready = False
        self.failed = ""
        self._process = None
        self._jobs = None

    def load(self) -> None:
        if self._process:
            return
        spawn = multiprocessing.get_context("spawn")
        self._jobs, results = spawn.Queue(5), spawn.Queue()
        self._process = spawn.Process(target=_work, args=(self._jobs, results), daemon=True, name="drowse-speech")
        self._process.start()
        threading.Thread(target=self._read, args=(self._process, results), daemon=True, name="speech").start()

    def unload(self) -> None:
        process, self._process, self.ready = self._process, None, False
        if process:
            process.terminate()

    def hear(self, utterance) -> None:
        if self.ready:
            try:
                self._jobs.put_nowait(utterance)
            except queue.Full:
                pass

    def _read(self, process, results) -> None:
        while process is self._process:
            try:
                kind, value = results.get(timeout=1)
            except queue.Empty:
                if process.is_alive() or process is not self._process:
                    continue
                kind, value = "failed", "the speech process stopped"
            if process is not self._process:
                return
            if kind == "ready":
                self.ready, self.failed = True, ""
            elif kind == "intent":
                intent, said, info = value
                if intent:
                    log.info("understood: %s", intent.kind)  # the words are never logged
                self.on_intent(intent, said, info)
            elif kind == "failed":
                log.error("speech recognition: %s", value)
                self.ready, self.failed = False, value
                time.sleep(10)
                if process is self._process:
                    self.unload()
                    self.load()
                return
