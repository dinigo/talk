import importlib.util
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "src" / "experiment" / "scratch_50.bak.py"
SPEC = importlib.util.spec_from_file_location("scratch_50_bak", MODULE_PATH)
assert SPEC and SPEC.loader
scratch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scratch)


def _params() -> object:
    return scratch.SynthParams(
        model_name="model",
        ref_audio_path=None,
        ref_text=None,
    )


def test_plan_creates_data_jobs_without_synthesizing():
    segment = scratch.AudioSegment(
        parts=[scratch.TextPart(text="first"), scratch.TextPart(text="second")],
        metadata=scratch.AudioMetadata(title="Episode"),
    )

    plan = segment.plan(_params())

    assert [job.text for job in scratch.text_jobs(plan)] == ["first", "second"]
    assert [job.priority for job in scratch.text_jobs(plan)] == [0, 1]


def test_scheduler_completes_jobs_and_stops(monkeypatch, tmp_path):
    def fake_cached_generate(*, text, **_):
        return tmp_path / f"{text}.flac"

    monkeypatch.setattr(scratch, "cached_generate", fake_cached_generate)
    params = _params()
    plan = scratch.ConcatJob(children=(
        scratch.TextJob(text="first", synth_params=params, priority=0),
        scratch.TextJob(text="second", synth_params=params, priority=1),
    ))

    scheduler = scratch.Scheduler(batch_size=1)
    paths = scheduler.synthesize(plan)

    assert {path.name for path in paths.values()} == {"first.flac", "second.flac"}
    assert scheduler._worker is not None and not scheduler._worker.is_alive()


def test_factory_routes_literal_text_to_podcast():
    production = scratch.ProductionFactory().create("Short episode text.")

    assert isinstance(production, scratch.Podcast)


def test_part_jobs_flattens_production_in_playback_order():
    def segment(*texts):
        return scratch.AudioSegment(
            parts=[scratch.TextPart(text=text) for text in texts],
            metadata=scratch.AudioMetadata(title="c"),
        )

    class TwoChapters(scratch.Production):
        def segments(self):
            return [segment("a", "b"), segment("c")]

    production = TwoChapters(output_dir=Path("/tmp"))
    plan = production.plan(_params())

    parts = list(scratch.part_jobs(plan))
    assert [job.text for job in parts] == ["a", "b", "c"]
    assert [job.priority for job in parts] == [0, 1, 2]


def test_take_ready_batches_only_compatible_jobs():
    scheduler = scratch.Scheduler(batch_size=3)
    compatible = _params()
    other = scratch.SynthParams(model_name="other", ref_audio_path=None, ref_text=None)
    head = scratch.TextJob(text="h", synth_params=compatible, priority=0)
    same = scratch.TextJob(text="s", synth_params=compatible, priority=1)
    different = scratch.TextJob(text="d", synth_params=other, priority=2)
    scheduler._jobs.put((same.priority, 1, same))
    scheduler._jobs.put((different.priority, 2, different))

    batch = scheduler._take_ready_compatible_jobs(head)

    assert [job.text for job in batch] == ["h", "s"]
    assert scheduler._jobs.get_nowait()[2] is different


def test_generate_keeps_successful_jobs_when_one_fails(monkeypatch):
    def fake_cached_generate(*, text, **_):
        if text == "poison":
            raise ValueError("poison chunk")
        return Path(f"/tmp/{text}.flac")

    monkeypatch.setattr(scratch, "cached_generate", fake_cached_generate)
    params = _params()
    good = scratch.TextJob(text="good", synth_params=params, priority=0)
    poison = scratch.TextJob(text="poison", synth_params=params, priority=1)
    scheduler = scratch.Scheduler(batch_size=2)

    scheduler._generate([good, poison])

    results = {}
    while not scheduler._results.empty():
        result = scheduler._results.get_nowait()
        results[result.job.text] = result
    assert results["good"].path == Path("/tmp/good.flac")
    assert isinstance(results["poison"].error, ValueError)


def test_executor_short_circuits_single_child_concat(monkeypatch):
    def fail(*_):
        raise AssertionError("should not re-encode a single rendered file")

    monkeypatch.setattr(scratch, "concat_audio", fail)
    params = _params()
    job = scratch.TextJob(text="only", synth_params=params, priority=0)
    plan = scratch.ConcatJob(children=(job,))
    rendered = Path("/tmp/only.flac")

    assert scratch.execute_plan(plan, {job.id: rendered}) == rendered


def test_segment_plans_pair_metadata_with_plan():
    class TwoChapters(scratch.Production):
        def segments(self):
            return [
                scratch.AudioSegment(
                    parts=[scratch.TextPart(text="a"), scratch.TextPart(text="b")],
                    metadata=scratch.AudioMetadata(title="One"),
                ),
                scratch.AudioSegment(
                    parts=[scratch.TextPart(text="c")],
                    metadata=scratch.AudioMetadata(title="Two"),
                ),
            ]

    plans = TwoChapters(output_dir=Path("/out")).segment_plans(_params())

    assert [sp.metadata.title for sp in plans] == ["One", "Two"]
    assert [job.priority for sp in plans for job in scratch.text_jobs(sp.plan)] == [0, 1, 2]


def test_render_in_order_emits_units_in_order_despite_late_completion(monkeypatch):
    params = _params()
    unit0 = scratch.ConcatJob(children=(
        scratch.TextJob(text="a", synth_params=params, priority=0),
    ))
    unit1 = scratch.ConcatJob(children=(
        scratch.TextJob(text="b", synth_params=params, priority=1),
    ))

    class OutOfOrderScheduler:
        """Completes unit1's job before unit0's; render must still emit 0 then 1."""

        def __init__(self, *_a, **_k):
            pass

        def stream(self, plan):
            yield scratch.JobResult(
                job=next(scratch.text_jobs(unit1)), path=Path("/tmp/b.flac"))
            yield scratch.JobResult(
                job=next(scratch.text_jobs(unit0)), path=Path("/tmp/a.flac"))

    monkeypatch.setattr(scratch, "execute_plan", lambda unit, paths: paths[
        next(scratch.text_jobs(unit)).id])

    emitted = list(scratch.render_in_order([unit0, unit1], OutOfOrderScheduler()))

    assert [index for index, _ in emitted] == [0, 1]
    assert emitted[0][1] == Path("/tmp/a.flac")
    assert emitted[1][1] == Path("/tmp/b.flac")


def test_filewriter_output_paths_differ_by_production():
    podcast_meta = scratch.AudioMetadata(title="Ep", album_artist="Show", date="2026-01-01")
    podcast = scratch.Podcast(
        segment=scratch.AudioSegment(parts=[scratch.TextPart(text="x")], metadata=podcast_meta),
        output_dir=Path("/out"),
    )
    book_meta = scratch.AudioMetadata(title="Ch1", track="03")
    book = scratch.Audiobook(
        chapter_segments=[scratch.AudioSegment(parts=[scratch.TextPart(text="x")], metadata=book_meta)],
        output_dir=Path("/out"),
    )

    podcast_path = scratch.FileWriter._output_path(podcast, podcast_meta)
    book_path = scratch.FileWriter._output_path(book, book_meta)

    assert podcast_path == Path("/out/Show/2026-01-01 — Ep.mp3")
    assert book_path == Path("/out/03 — Ch1.mp3")


def test_cli_parses_source_and_playback_flag():
    args = scratch.build_arg_parser().parse_args(["Hello world", "--play", "-b", "5"])

    assert args.source == "Hello world"
    assert args.play is True
    assert args.batch_size == 5


def test_pipeline_binds_interchangeable_consumers():
    assert issubclass(scratch.FileWriter, scratch.Consumer)
    assert issubclass(scratch.Player, scratch.Consumer)

    seen = {}

    class RecordingConsumer(scratch.Consumer):
        def consume(self, production, synth_params):
            seen["production"] = production
            return [Path("/out/episode.mp3")]

    params = _params()
    written = scratch.Pipeline(RecordingConsumer()).run("Short episode text.", params)

    assert isinstance(seen["production"], scratch.Podcast)
    assert written == [Path("/out/episode.mp3")]


