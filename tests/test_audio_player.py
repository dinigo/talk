"""Tests for AudioPlayer — focusing on seek correctness."""
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import time

import numpy as np
import sounddevice as sd
import soundfile as sf

from src.core.audio.player import AudioPlayer

CACHE_DIR = Path(__file__).parent / "cache"
SAMPLE_RATE = 24_000


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_stream():
    """Return a mock that mimics sounddevice.OutputStream."""
    stream = MagicMock()
    stream.start = MagicMock()
    stream.stop = MagicMock()
    stream.close = MagicMock()
    return stream


def _make_player(chunks: list[np.ndarray]) -> AudioPlayer:
    """Create a player with `chunks` already queued, stream mocked as playing."""
    with patch("sounddevice.OutputStream") as MockStream:
        mock_stream = _fake_stream()
        MockStream.return_value = mock_stream

        player = AudioPlayer(sample_rate=SAMPLE_RATE)

        # Force the player to believe it's playing so flush() is not a no-op.
        player.playing = True
        player.stream = mock_stream

        for chunk in chunks:
            player._chunks.append(np.asarray(chunk, dtype=np.float32))
            with player.buffer_lock:
                player.audio_buffer.append(np.asarray(chunk, dtype=np.float32))

        return player


def _load_ogg_chunks(n: int = 5) -> list[np.ndarray]:
    """Load the first `n` OGG files from cache, or synthesize tones when absent."""
    files = sorted(CACHE_DIR.glob("*.ogg"))[:n]
    if not files:
        t = np.arange(10 * SAMPLE_RATE) / SAMPLE_RATE
        return [
            (0.1 * np.sin(2 * np.pi * (220 + 55 * i) * t)).astype(np.float32)
            for i in range(n)
        ]
    chunks = []
    for f in files:
        audio, _ = sf.read(str(f), dtype="float32")
        if audio.ndim == 2:
            audio = audio[:, 0]
        chunks.append(audio)
    return chunks


# ---------------------------------------------------------------------------
# Core bug: drain_event must NOT be set after seek
# ---------------------------------------------------------------------------

class TestDrainEventAfterSeek:
    """The root cause of 'seeking quits the player'."""

    def test_skip_forward_does_not_set_drain_event(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)
        player.drain_event.clear()

        with patch.object(player, "start_stream"):
            player.skip_forward()

        assert not player.drain_event.is_set(), (
            "skip_forward set drain_event — wait_for_drain() would unblock and exit"
        )

    def test_skip_back_does_not_set_drain_event(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)
        player.drain_event.clear()

        with patch.object(player, "start_stream"):
            player.skip_back()

        assert not player.drain_event.is_set()

    def test_multiple_seeks_do_not_set_drain_event(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(10)]
        player = _make_player(chunks)
        player.drain_event.clear()

        with patch.object(player, "start_stream"):
            for _ in range(4):
                player.skip_forward()

        assert not player.drain_event.is_set()


# ---------------------------------------------------------------------------
# Stream restart after seek
# ---------------------------------------------------------------------------

class TestStreamRestartAfterSeek:
    def test_skip_forward_starts_stream_when_buffer_has_data(self):
        chunks = [np.ones(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)

        started = []
        with patch.object(player, "start_stream",
                          side_effect=lambda: started.append(1)):
            player.skip_forward()

        assert started, "start_stream was not called after skip_forward"

    def test_skip_forward_on_empty_player_does_nothing(self):
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        # No chunks queued — skip_forward should be a no-op
        player.skip_forward()
        assert not player.playing

    def test_replay_from_advances_after_skip_forward(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)

        with patch.object(player, "start_stream"):
            player.skip_forward()

        assert player._replay_from >= 1, "_replay_from did not advance"

    def test_replay_from_decreases_after_skip_back(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)
        player._replay_from = 3  # simulate we're mid-way

        with patch.object(player, "start_stream"):
            player.skip_back()

        assert player._replay_from < 3

    def test_paused_flag_cleared_after_seek(self):
        chunks = [np.zeros(SAMPLE_RATE, dtype=np.float32) for _ in range(5)]
        player = _make_player(chunks)
        player.paused = True

        with patch.object(player, "start_stream"):
            player.skip_forward()

        assert not player.paused


# ---------------------------------------------------------------------------
# _current_idx estimation
# ---------------------------------------------------------------------------

class TestCurrentIdx:
    def test_returns_replay_from_when_no_future_chunks(self):
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        player._replay_from = 3
        assert player._current_idx() == 3

    def test_current_idx_within_range(self):
        chunks = [np.zeros(1000, dtype=np.float32) for _ in range(5)]
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        player._chunks = chunks
        player._replay_from = 0
        # Simulate 2500 buffered samples (between chunk 2 and 3)
        with patch.object(player, "buffered_samples", return_value=2500):
            idx = player._current_idx()
        assert 0 <= idx < 5

    def test_current_idx_never_exceeds_chunk_count(self):
        chunks = [np.zeros(100, dtype=np.float32) for _ in range(3)]
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        player._chunks = chunks
        player._replay_from = 0
        with patch.object(player, "buffered_samples", return_value=0):
            idx = player._current_idx()
        assert idx < len(chunks)


# ---------------------------------------------------------------------------
# wait_for_drain while paused: the "program never exits" bug
# ---------------------------------------------------------------------------

class TestWaitForDrainWhilePaused:
    """
    pause() stops the stream but leaves playing=True.
    wait_for_drain() must auto-resume so drain_event is eventually set.
    """

    def test_wait_for_drain_resumes_if_paused(self):
        """wait_for_drain should not block forever when the player is paused."""
        player = AudioPlayer(sample_rate=SAMPLE_RATE)

        mock_stream = _fake_stream()
        player.stream = mock_stream
        player.playing = True
        player.paused = True

        # After resume(), pretend the stream drains immediately
        def fake_resume():
            player.paused = False
            player.playing = False
            player.drain_event.set()

        with patch.object(player, 'resume', side_effect=fake_resume):
            result = threading.Event()
            def _run():
                player.wait_for_drain()
                result.set()

            t = threading.Thread(target=_run)
            t.start()
            completed = result.wait(timeout=2.0)

        assert completed, "wait_for_drain() blocked forever while paused"

    def test_wait_for_drain_calls_resume_when_paused(self):
        """wait_for_drain must call resume() before delegating to super()."""
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        player.playing = True
        player.paused = True
        player.stream = _fake_stream()

        resumed = []

        def fake_resume():
            player.paused = False
            player.playing = False
            player.drain_event.set()
            resumed.append(True)

        with patch.object(player, 'resume', side_effect=fake_resume):
            player.wait_for_drain()

        assert resumed, "resume() was not called by wait_for_drain()"

    def test_wait_for_drain_does_not_resume_if_not_paused(self):
        """wait_for_drain must not call resume() when already playing."""
        player = AudioPlayer(sample_rate=SAMPLE_RATE)
        player.playing = False   # stream already drained
        player.paused = False

        resumed = []
        with patch.object(player, 'resume', side_effect=lambda: resumed.append(True)):
            player.wait_for_drain()  # should return immediately (playing=False, buffer empty)

        assert not resumed, "resume() was unexpectedly called"

# ---------------------------------------------------------------------------
# FakeStream: simulates sounddevice.OutputStream for integration tests
# ---------------------------------------------------------------------------

class FakeStream:
    """
    Replaces sounddevice.OutputStream. Drains the player's audio_buffer by
    running the real callback in a thread, mimicking the sounddevice engine.
    Uses a large block and no sleep to drain as fast as possible.
    """
    BLOCK = 8192  # large block to drain fast in tests

    def __init__(self, callback, finished_callback):
        self._callback = callback
        self._finished_callback = finished_callback
        self._thread: threading.Thread | None = None
        self._running = threading.Event()

    def start(self):
        self._running.set()
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def stop(self):
        self._running.clear()
        if self._thread:
            self._thread.join(timeout=1.0)

    def close(self):
        self.stop()

    def _drain(self):
        outdata = np.zeros((self.BLOCK, 1), dtype=np.float32)
        while self._running.is_set():
            try:
                self._callback(outdata, self.BLOCK, None, None)
            except sd.CallbackStop:
                self._finished_callback()
                break
            time.sleep(0.005)  # keep drain slower than the tests' pause/seek timing


def _make_integration_player(chunks: list[np.ndarray]) -> AudioPlayer:
    """Player backed by FakeStream so the real callback loop is exercised."""
    player = AudioPlayer(sample_rate=SAMPLE_RATE)

    def fake_output_stream(**kwargs):
        return FakeStream(kwargs["callback"], kwargs["finished_callback"])

    player._patch = patch("sounddevice.OutputStream", side_effect=fake_output_stream)  # ty: ignore[unresolved-attribute]
    player._patch.start()  # ty: ignore[unresolved-attribute]

    for chunk in chunks:
        player.queue_audio(chunk)

    return player


# ---------------------------------------------------------------------------
# Integration tests
# ---------------------------------------------------------------------------

class TestIntegration:
    """End-to-end tests using FakeStream so the real callback loop is exercised."""

    def setup_method(self):
        self.chunks = _load_ogg_chunks(n=2)  # keep small so fast-drain completes quickly

    def _make(self) -> AudioPlayer:
        return _make_integration_player(self.chunks)

    def test_wait_for_drain_completes_without_seeking(self):
        """Audio drains naturally and wait_for_drain() returns within timeout."""
        player = self._make()
        try:
            completed = threading.Event()
            threading.Thread(target=lambda: (player.wait_for_drain(), completed.set()), daemon=True).start()
            assert completed.wait(timeout=10), "wait_for_drain() did not complete"
        finally:
            player._patch.stop()  # ty: ignore[unresolved-attribute]

    def test_seek_forward_does_not_cause_premature_exit(self):
        """
        Seeking while wait_for_drain() is blocking must not cause it to return
        before the re-queued audio has also drained. We verify this by ensuring
        wait_for_drain() is still blocking (completed=False) immediately after
        a seek that happens before drain has finished.
        """
        player = self._make()
        try:
            import time

            completed = threading.Event()
            threading.Thread(target=lambda: (player.wait_for_drain(), completed.set()), daemon=True).start()

            # Pause to prevent draining, seek, then verify we're still waiting
            player.pause()
            time.sleep(0.02)
            player.skip_forward()
            # Immediately after seeking: audio should not yet be drained
            # (we are paused; drain will only finish once we resume)
            assert not completed.is_set(), (
                "wait_for_drain() returned immediately after seek — program exited prematurely"
            )

            player.resume()  # let it finish
            assert completed.wait(timeout=5), "wait_for_drain() never completed"
        finally:
            player._patch.stop()  # ty: ignore[unresolved-attribute]

    def test_wait_for_drain_completes_after_seek(self):
        """Seeking mid-playback must not prevent wait_for_drain() from completing."""
        player = self._make()
        try:
            import time
            completed = threading.Event()
            threading.Thread(target=lambda: (player.wait_for_drain(), completed.set()), daemon=True).start()
            time.sleep(0.05)
            player.skip_forward()
            assert completed.wait(timeout=15), "wait_for_drain() never completed after a seek"
        finally:
            player._patch.stop()  # ty: ignore[unresolved-attribute]

    def test_wait_for_drain_completes_after_multiple_seeks(self):
        """Multiple seeks must not prevent eventual clean exit."""
        player = self._make()
        try:
            import time
            completed = threading.Event()
            threading.Thread(target=lambda: (player.wait_for_drain(), completed.set()), daemon=True).start()
            for _ in range(3):
                time.sleep(0.03)
                player.skip_forward()
            assert completed.wait(timeout=20), "wait_for_drain() never completed after multiple seeks"
        finally:
            player._patch.stop()  # ty: ignore[unresolved-attribute]

    def test_wait_for_drain_completes_after_pause(self):
        """Pausing then calling wait_for_drain() must auto-resume and complete."""
        player = self._make()
        try:
            import time
            time.sleep(0.02)
            player.pause()
            completed = threading.Event()
            threading.Thread(target=lambda: (player.wait_for_drain(), completed.set()), daemon=True).start()
            assert completed.wait(timeout=15), "wait_for_drain() hung while player was paused"
        finally:
            player._patch.stop()  # ty: ignore[unresolved-attribute]


def test_cli_player_uses_first_chunk_sample_rate_and_keeps_later_audio_in_sync():
    player = AudioPlayer()
    with patch("sounddevice.OutputStream") as stream:
        player.queue_audio(np.zeros(320), sample_rate=32_000)
        player.queue_audio(np.zeros(240), sample_rate=24_000)

        assert stream.call_count == 1
        assert stream.call_args.kwargs["samplerate"] == 32_000
        assert player.buffered_samples() == 640
        player.stop()


# ---------------------------------------------------------------------------

class TestSmokeWithRealAudio:
    """Load real cached OGG files and exercise seek paths without actual playback."""

    def setup_method(self):
        self.chunks = _load_ogg_chunks(n=5)

    def test_chunks_loaded(self):
        assert len(
            self.chunks) >= 3, "Need at least 3 OGG chunks for seek tests"

    def test_skip_forward_does_not_drain_with_real_audio(self):
        player = _make_player(self.chunks)
        player.drain_event.clear()

        with patch.object(player, "start_stream"):
            player.skip_forward()

        assert not player.drain_event.is_set()

    def test_buffer_contains_remaining_chunks_after_skip(self):
        player = _make_player(self.chunks)

        with patch.object(player, "start_stream"):
            player.skip_forward()

        # After skipping, buffer should contain chunks from _replay_from onwards
        expected_samples = sum(
            len(c) for c in self.chunks[player._replay_from:])
        assert player.buffered_samples() == expected_samples

    def test_seek_to_last_chunk_does_not_seek_beyond(self):
        player = _make_player(self.chunks)
        player._replay_from = len(self.chunks) - 1

        with patch.object(player, "start_stream"):
            # Force current to be the last chunk
            with patch.object(player, "_current_idx",
                              return_value=len(self.chunks) - 1):
                player.skip_forward()  # should be a no-op

        # _replay_from should not go out of bounds
        assert player._replay_from <= len(self.chunks)

    def test_round_trip_skip_forward_and_back(self):
        player = _make_player(self.chunks)

        with patch.object(player, "start_stream"):
            initial_replay = player._replay_from
            player.skip_forward()
            after_forward = player._replay_from
            player.skip_back()
            after_back = player._replay_from

        assert after_forward > initial_replay
        assert after_back < after_forward
