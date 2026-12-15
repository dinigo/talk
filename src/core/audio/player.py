import threading
from collections import deque

import numpy as np

from src.core.logger import logger


class AudioPlayer:
    def __init__(self, sample_rate: int = 0, buffer_size: int = 0):
        self.sample_rate = sample_rate
        self.buffer_size = buffer_size
        self.stream = None
        self.playing = False
        self.paused = False
        self.audio_buffer: deque[np.ndarray] = deque()
        self.buffer_lock = threading.Lock()
        self.drain_event = threading.Event()
        self._control_lock = threading.RLock()
        self._draining = False
        self._end_of_audio = False
        self._chunks: list[np.ndarray] = []
        self._replay_from: int = 0  # index in _chunks of the first chunk in the current buffer
        self._speed: float = 1.0

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, value: float) -> None:
        if value <= 0:
            raise ValueError("Speed must be positive")
        if value > self.speed:
            logger.info('🔼  Speed Up')
        else:
            logger.info('🔽  Speed Down')
        with self._control_lock:
            self._speed = value
            if self._chunks:
                self._requeue_from(self._current_idx())

    def queue_audio(self, samples, sample_rate: int | None = None):
        chunk = np.asarray(samples, dtype=np.float32)
        if not len(chunk):
            return
        if chunk.ndim > 1:
            chunk = chunk.mean(axis=1)
        with self._control_lock:
            if not self.sample_rate:
                self.sample_rate = sample_rate or 24_000
            if sample_rate and sample_rate != self.sample_rate:
                count = max(1, round(len(chunk) * self.sample_rate / sample_rate))
                positions = np.arange(count) * sample_rate / self.sample_rate
                chunk = np.interp(positions, np.arange(len(chunk)), chunk).astype(np.float32)
            self._chunks.append(chunk)
            with self.buffer_lock:
                self.audio_buffer.append(chunk)
            if not self.playing:
                self.start_stream()

    def pause(self):
        with self._control_lock:
            if self.playing and self.stream and not self.paused:
                self.stream.stop()
                self.paused = True

    def resume(self):
        with self._control_lock:
            if self.paused and self.stream:
                self.stream.start()
                self.paused = False

    def start_stream(self):
        """Start stream at adjusted sample rate for tape-speed effect (speed and pitch scale together)."""
        import sounddevice as sd

        self.drain_event.clear()
        self.stream = sd.OutputStream(
            samplerate=int(self.sample_rate * self._speed), channels=1,
            dtype="float32", blocksize=self.buffer_size, callback=self.callback,
            finished_callback=self._stream_finished,
        )
        self.playing = True
        try:
            self.stream.start()
        except BaseException:
            self.stop_stream()
            raise

    def stop_stream(self):
        with self.buffer_lock:
            self._end_of_audio = False
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self.paused = self.playing = False

    def callback(self, outdata, frames, time, status):
        import sounddevice as sd

        outdata.fill(0)
        filled = 0
        with self.buffer_lock:
            while filled < frames and self.audio_buffer:
                samples = self.audio_buffer[0]
                count = min(frames - filled, len(samples))
                outdata[filled:filled + count, 0] = samples[:count]
                filled += count
                if count == len(samples):
                    self.audio_buffer.popleft()
                else:
                    self.audio_buffer[0] = samples[count:]
            if self._draining and not self.audio_buffer:
                self._end_of_audio = True
                raise sd.CallbackStop()

    def _stream_finished(self):
        with self.buffer_lock:
            if self._end_of_audio:
                self.playing = False
                self.drain_event.set()

    def buffered_samples(self):
        with self.buffer_lock:
            return sum(map(len, self.audio_buffer))

    def wait_for_drain(self):
        """Auto-resume if paused so the stream can drain and the program can exit."""
        with self._control_lock:
            if self.paused:
                self.resume()
            with self.buffer_lock:
                self._draining = True
                playing = self.playing
        if playing:
            self.drain_event.wait()

    def stop(self):
        with self._control_lock:
            self.stop_stream()
            with self.buffer_lock:
                self.audio_buffer.clear()
                self._draining = False
            self._chunks.clear()
            self._replay_from = 0
            self.drain_event.set()

    def toggle_pause(self):
        if self.paused:
            self.resume()
            logger.info('▶️  Resumed')
        else:
            self.pause()
            logger.info('⏸️  Paused')

    def _current_idx(self) -> int:
        """Estimate the index of the chunk currently at the playback head."""
        buffered = self.buffered_samples()
        future = self._chunks[self._replay_from:]
        if not future:
            return self._replay_from
        accumulated = 0
        for i, chunk in enumerate(reversed(future)):
            accumulated += len(chunk)
            if accumulated >= buffered:
                return self._replay_from + (len(future) - 1 - i)
        return self._replay_from

    def _requeue_from(self, idx: int) -> None:
        """Stop current playback and replay history from idx without signalling drain."""
        self.stop_stream()
        with self.buffer_lock:
            self.audio_buffer.clear()
            self.audio_buffer.extend(self._chunks[idx:])

        self._replay_from = idx
        if self.buffered_samples():
            self.start_stream()

    def skip_back(self) -> None:
        with self._control_lock:
            if not self._chunks:
                return
            target = max(0, self._current_idx() - 1)
            self._requeue_from(target)
            logger.info(f'⏮️  Chunk {target + 1}/{len(self._chunks)}   ')

    def skip_forward(self) -> None:
        with self._control_lock:
            target = self._current_idx() + 1
            if target >= len(self._chunks):
                return  # nothing generated yet beyond current chunk
            self._requeue_from(target)
            logger.info(f'⏭️  Chunk {target + 1}/{len(self._chunks)}   ')
