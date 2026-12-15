import hashlib
import os
import sys
import time
from argparse import ArgumentParser
from pathlib import Path
from typing import Any, Sequence, Iterator

import yaml

from src.core.config import TTS_RSS_TOP, PODCAST_OUTPUT_PATH, TTS_MODEL, TTS_CACHE_FOLDER
from src.core.config import VOICES, RSS_SOURCES, resolve_intro
from src.core.audio.voice import resolve_voice, voices_for_language
from src.core.errors import TalkError
from src.core.naming import safe_filename

from src.core.audio.audio import audiobook, speech
from src.core.logger import logger, escape
from src.core.sources.text import get_article_text, detect_language

CONVERTED_POST_LIST = TTS_CACHE_FOLDER / '.converted'
CONVERTED_POST_LIST.touch() # ensure it exists for the first run


def format_published(published_parsed: time.struct_time) -> str:
    delta = time.time() - time.mktime(published_parsed)
    minutes = int(delta / 60)
    hours = int(delta / 3600)
    days = int(delta / 86400)
    months = int(days / 30)
    years = int(days / 365)

    if minutes < 60:
        return f"{minutes}min ago"
    elif hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    elif days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    elif months < 12:
        return f"{months} month{'s' if months != 1 else ''} ago"
    else:
        return f"{years} year{'s' if years != 1 else ''} ago"


def get_posts(
        url: str,
        top: int,
        exclude_keywords: Sequence[str],
) -> list[Any]:
    import feedparser
    feed = feedparser.parse(url)
    # sanitize excluded keywords
    exclude = [
        ekw.strip().lower()
        for ekw in exclude_keywords if ekw.strip()
    ]
    with open(TTS_CACHE_FOLDER / ".converted", "r") as converted_file:
        already_converted = converted_file.read().split('\n')

    candidate_posts = []
    posts = feed.entries
    # sort from newest to oldest
    if len(posts) > 0:
        if posts[0].published_parsed and posts[0].published_parsed is not None:
            posts = sorted(posts, key=lambda p: time.mktime(p.published_parsed), reverse=True)

    for post in posts:
        if len(candidate_posts) < top:
            censor_ok = not any(ekw in post.title.lower() for ekw in exclude)
            converted_yet = post.link in already_converted
            icon = "🆕"
            index = f"{(len(candidate_posts) + 1):0>3}"
            if not censor_ok:
                icon = "🤬"
            elif converted_yet:
                icon = "👌"
            if censor_ok and not converted_yet:
                candidate_posts.append(post)
            else:
                index = '—'

            published_date = ""
            if hasattr(post, "published_parsed") and post.published_parsed is not None:
                published_date = f"{format_published(post.published_parsed)} — "
            logger.info(
                f' {icon}  {index}. Published: {escape(published_date)}'
                f'[underline link={post.link}]{escape(post.title)}[/]')
        else:
            break
    return candidate_posts


def select_voice_for_article(title: str, voices: dict) -> str:
    """Deterministically pick a voice name for a given article title. """
    voice_names = sorted(voices.keys())
    if not voice_names:
        raise RuntimeError("No voices configured in voices.yaml")
    digest = hashlib.sha256(title.encode("utf-8")).hexdigest()
    index = int(digest, 16) % len(voice_names)
    return voice_names[index]


def select_voice_for_article_by_lang(title: str, text: str) -> str:
    """Pick a voice for an article, restricted to voices that speak its language. """
    eligible = VOICES
    try:
        lang = detect_language(text)
        eligible = voices_for_language(lang) or VOICES
    except Exception as exc:
        logger.warning(f"⚠️  Language detection failed, using all voices [{eligible}]: {exc}")
    return select_voice_for_article(title, eligible)


def process_source(
        *,
        name: str,
        url: str,
        voice: str | None,
        intro_clip,
        top: int,
        exclude: Sequence[str],
        model: str,
        output: str,
        read: bool,
        dry_run: bool,
) -> None:
    """Fetch and synthesize the top articles of a single feed."""
    logger.info(f'📰  [bold]{escape(name)}[/] — {escape(url)}')
    posts = get_posts(url, top, exclude)
    if dry_run:
        return
    for post in posts:
        post_body, post_metadata = get_article_text(post.link)
        voice_name = voice or select_voice_for_article_by_lang(post.title, post_body)
        selected_voice = VOICES[voice_name]
        ref_audio, ref_text = resolve_voice(voice_name)
        logger.info(f'🎙️  Using voice: [bold]{escape(str(selected_voice.display))}[/]')
        try:
            if read:
                speech(
                    text=post_body,
                    model_name=model,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    intro_clip=intro_clip,
                    intro_title=post.title,
                )
            else:
                # Audiobookshelf podcast libraries only scan items nested in
                # their own sub-folder; group episodes under a per-show (site)
                # folder so the scanner detects them.
                show = safe_filename(post_metadata.album or post_metadata.album_artist
                                     or post_metadata.publisher or "Podcast")
                audiobook(
                    text=post_body,
                    model_name=model,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    metadata=post_metadata,
                    output_dir=f"{output}/{show}",
                    intro_clip=intro_clip,
                    intro_title=post.title,
                )
        except (RuntimeError, TalkError) as rte:
            logger.error(rte)
            continue
        # record the newly converted url so re-runs skip it
        with open(CONVERTED_POST_LIST, "a") as f:
            f.write(post.link + '\n')


def main():
    parser = ArgumentParser()
    parser.add_argument("url", type=str, nargs='?', default=None,
                        help="RSS feed URL. If omitted, every feed under `rss:` "
                             "in config.yaml is generated.")
    parser.add_argument("--top", type=int, default=TTS_RSS_TOP)
    parser.add_argument("--output", type=os.path.expanduser,
                        default=PODCAST_OUTPUT_PATH)
    parser.add_argument("--exclude", type=lambda s: s.split(","),
                        default=["podcast", "🎙", "vídeo"])
    parser.add_argument("--read", action='store_true', default=False)
    parser.add_argument("--dry-run", action='store_true', default=False)
    parser.add_argument("--voice", type=str, choices=sorted(VOICES.keys()), default=None,
                        help='Voice identifier from config.yaml (e.g. "example"). '
                             'Overrides the per-feed and automatic voice selection. '
                             'If not set, a voice is chosen automatically per article, '
                             'deterministically based on the article title, so re-running '
                             'the command picks the same voice for the same article.')
    parser.add_argument('--intro', type=str, default=None,
                        help='Musical intro (entradilla) clip name, "random", or '
                             '"false"/"none" to disable. Overrides the per-feed '
                             '`intro:` for every feed processed.')
    parser.add_argument('--no-intro', action='store_true', default=False,
                        help='Disable the musical intro (entradilla) for every feed.')

    args = parser.parse_args()

    # CLI intro override (applies to every feed). When not overridden, each feed
    # falls back to its own `intro:` config.
    intro_overridden = args.no_intro or args.intro is not None
    intro_override: bool | str | None = False if args.no_intro else args.intro

    def _intro_clip(feed_spec: bool | str | None):
        """Resolve the intro for a feed, honouring the CLI override, logging failures."""
        spec = intro_override if intro_overridden else feed_spec
        try:
            return resolve_intro(spec)
        except (KeyError, FileNotFoundError) as err:
            logger.error(f"⚠️  Intro disabled: {err}")
            return None

    try:
        if args.url:
            # Single ad-hoc feed: default to a random intro unless overridden.
            process_source(
                name=args.url, url=args.url, voice=args.voice,
                intro_clip=_intro_clip(None),
                top=args.top, exclude=args.exclude, model=TTS_MODEL,
                output=args.output,
                read=args.read, dry_run=args.dry_run,
            )
        else:
            if not RSS_SOURCES:
                logger.error("No URL given and no feeds configured under `rss:` "
                             "in config.yaml.")
                sys.exit(1)
            for feed_name, source in RSS_SOURCES.items():
                process_source(
                    name=feed_name, url=source.url,
                    voice=args.voice or source.voice,
                    intro_clip=_intro_clip(source.intro),
                    top=source.top or args.top,
                    exclude=source.exclude or args.exclude,
                    model=TTS_MODEL,
                    output=args.output, read=args.read, dry_run=args.dry_run,
                )
    # keyboard interrupt in the outermost layer to kill the whole process
    except KeyboardInterrupt:
        logger.info('🛑  Stopped')


if __name__ == '__main__':
    main()
