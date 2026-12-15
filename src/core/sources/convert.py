"""Turn an EPUB, PDF or Markdown file into per-chapter audiobook MP3 files.

Pipeline per chapter:
1. read chapter text + book metadata from the source (:mod:`src.core.sources.epub` for
   ``.epub``, :mod:`src.core.sources.pdf` for ``.pdf``, :mod:`src.core.sources.markdown` for ``.md``, dispatched by
   :func:`src.core.sources.source.open_book`)
2. extract the cover image once
3. split text with a recursive splitter whose largest unit is a
   sentence (falling back to clauses)
4. each chunk is generated + cached individually, then concatenated into one
   MP3 (reusing :func:`audio.audiobook`)
5. tag the MP3 with chapter number, book title, chapter title, cover, etc.
"""
from pathlib import Path
from typing import Callable, Optional, Sequence

from src.core.audio.audio import audiobook
from src.core.audio.voice import select_voice, resolve_voice
from src.core.sources.source import Book, Chapter, open_book
from src.core.config import TTS_OUTPUT_PATH, resolve_intro
from src.core.logger import logger
from src.core.naming import safe_filename
from src.core.sources.text import SENTENCE_RE, CLAUSE_RE

# recursive splitter: biggest unit is a sentence, then clauses
CHAPTER_SEPARATORS = (SENTENCE_RE, CLAUSE_RE)


def _safe(name: str) -> str:
    return safe_filename(name, fallback="")


def epub_to_audiobook(
        epub_path: str | Path,
        model_name: str,
        output_dir: Optional[str | Path] = None,
        chapters: Optional[Sequence[int]] = None,
        ref_audio: Optional[Path] = None,
        ref_text: Optional[str] = None,
        overwrite: bool = False,
        random_voice_per_chapter: bool = False,
        book_intros: bool = False,
        **gen_kwargs,
) -> list[Path]:
    """Generate one MP3 per selected chapter from an ``.epub``, ``.pdf`` or ``.md``.

    ``chapters`` is a list of 1-based indices; ``None`` means every content
    chapter. ``output_dir`` defaults to ``<TTS_OUTPUT_PATH>/<book-title> —
    <author>``. Existing chapter MP3s are skipped
    (resume) unless ``overwrite`` is set. ``random_voice_per_chapter`` ignores
    supplied voice references and picks one language-compatible voice per chapter,
    shared by all its chunks and intro. ``book_intros`` adds a musical intro
    announcing only the chapter title; both options default to off. Without
    supplied references, the default selects one automatic voice for the book."""
    book = open_book(epub_path)
    if output_dir is None:
        folder = _safe(" — ".join(filter(None, [book.title, book.author])))
        output_dir = TTS_OUTPUT_PATH / (folder or book.path.stem)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cover = book.extract_cover(output_dir)

    targets = book.content_chapters
    if chapters is not None:
        wanted = set(chapters)
        targets = [c for c in targets if c.index in wanted]
        if not targets:
            raise ValueError(
                f"No chapters matched {sorted(wanted)}; "
                f"book has {len(book.content_chapters)} content chapter(s)")

    if not random_voice_per_chapter and ref_audio is None and ref_text is None:
        prose = "\n".join(chapter.text[:1000] for chapter in targets[:10])
        name = select_voice(text=prose, fallback=None)
        if name:
            ref_audio, ref_text = resolve_voice(name)

    logger.info(f"🎧  Generating {len(targets)} chapter(s) from “{book.title}”")
    outputs: list[Path] = []
    for chapter in targets:
        outputs.append(convert_chapter(
            book, chapter, model_name, output_dir, cover,
            ref_audio=ref_audio, ref_text=ref_text,
            overwrite=overwrite,
            random_voice_per_chapter=random_voice_per_chapter,
            book_intros=book_intros, **gen_kwargs))
    return outputs


def convert_chapter(
        book: Book,
        chapter: Chapter,
        model_name: str,
        output_dir: Path,
        cover: Optional[Path],
        ref_audio: Optional[Path] = None,
        ref_text: Optional[str] = None,
        overwrite: bool = False,
        progress_callback: Optional[Callable[[dict], None]] = None,
        random_voice_per_chapter: bool = False,
        book_intros: bool = False,
        intro: Optional[str] = None,
        **gen_kwargs,
) -> Path:
    metadata = book.metadata_for(chapter, cover)
    # Chapter files already live inside the book's own folder, so repeating the
    # book title in every filename is redundant — just "<number> — <title>".
    filename = _safe(f"{chapter.index:02d} — {chapter.title}") + ".mp3"
    output_file = output_dir / filename
    if output_file.exists() and not overwrite:
        logger.info(
            f"⏭️  Chapter {chapter.index}: “{chapter.title}” already exists, "
            f"skipping → {output_file.name} (use --overwrite to regenerate)")
        return output_file
    if random_voice_per_chapter:
        # Resolve once at the chapter boundary, never at the chunk boundary.
        name = select_voice(text=chapter.text, fallback=None)
        if not name:
            raise ValueError(
                f"No compatible reference voice found for chapter {chapter.index}. "
                "Configure a voice for its language or disable random voice per chapter.")
        ref_audio, ref_text = resolve_voice(name)
    if book_intros:
        try:
            gen_kwargs["intro_clip"] = resolve_intro(intro)
            gen_kwargs["intro_title"] = chapter.title
            gen_kwargs["intro_text_prefix"] = chapter.narration_prefix
        except (KeyError, FileNotFoundError) as err:
            logger.warning(f"⚠️  Book intro disabled: {err}")
    logger.info(
        f"📝  Chapter {chapter.index}: “{chapter.title}” "
        f"({len(chapter.text):,} chars) → {output_file.name}")
    return audiobook(
        text=chapter.text,
        model_name=model_name,
        ref_audio=ref_audio,
        ref_text=ref_text,
        output_file=output_file,
        metadata=metadata,
        separators=CHAPTER_SEPARATORS,
        progress_callback=progress_callback,
        **gen_kwargs,
    )


def _cli() -> None:
    import argparse
    from src.core.config import TTS_MODEL

    parser = argparse.ArgumentParser(
        prog="book2audiobook",
        description="Convert epub/pdf/markdown chapters to tagged audiobook MP3s")
    parser.add_argument("epub", type=Path, help="path to the .epub, .pdf or .md file")
    parser.add_argument("-o", "--output", type=Path, default=None,
                        help="output folder (default: <title> — <author>)")
    parser.add_argument("-c", "--chapter", type=int, action="append",
                        dest="chapters",
                        help="1-based chapter index (repeatable); default all")
    parser.add_argument("-r", "--ref-audio", type=Path, default=None)
    parser.add_argument("-t", "--ref-text", type=str, default=None)
    parser.add_argument("-v", "--voice", type=str, default=None,
                        help="named voice from config.yaml (overrides --ref-audio/--ref-text)")
    parser.add_argument("--overwrite", action="store_true",
                        help="regenerate chapters even if their MP3 already exists")
    parser.add_argument("-l", "--list", action="store_true",
                        help="list content chapters and exit")
    args = parser.parse_args()

    if args.list:
        for c in open_book(args.epub).content_chapters:
            logger.info(f"  {c.index:>3}  {c.title}  ({len(c.text):,} chars)")
        return

    ref_audio, ref_text = args.ref_audio, args.ref_text
    if args.voice:
        from src.core.audio.voice import resolve_voice
        try:
            ref_audio, ref_text = resolve_voice(args.voice)
        except KeyError as err:
            parser.error(str(err))

    outputs = epub_to_audiobook(
        args.epub, model_name=TTS_MODEL, output_dir=args.output,
        chapters=args.chapters, ref_audio=ref_audio, ref_text=ref_text,
        overwrite=args.overwrite)
    for path in outputs:
        logger.info(f"✅  Wrote {path}")


if __name__ == "__main__":
    _cli()
