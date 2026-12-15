import argparse
import os
import sys
from typing import Any
from pathlib import Path
from signal import signal, SIGINT, SIG_IGN

import yaml

from src.core.audio.audio import audiobook, speech
from src.core.sources.text import text_factory
from src.core.config import (
    TTS_MODEL, TTS_REF_AUDIO, TTS_REF_TEXT,
    TTS_TEMPERATURE, TTS_OUTPUT_PATH,
    PODCAST_OUTPUT_PATH, TTS_TOP_P, TTS_TOP_K, TTS_REPETITION_PENALTY,
)
from src.core.logger import logger
from src.core.errors import TalkError
from src.core.naming import safe_filename
from src.core.audio.voice import resolve_voice, voice_gen_args


def get_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="talk",
        description="TTS cli tool",
    )

    # cli
    parser.add_argument('-e', '--temperature',
                        type=float,
                        help='Sampling temperature. Higher = more expressive/'
                             'varied prosody (model range ~0.7–1.2).',
                        default=TTS_TEMPERATURE)
    parser.add_argument('--top-p',
                        type=float,
                        help='Nucleus sampling probability. Higher = more '
                             'variety/expressiveness.',
                        default=TTS_TOP_P)
    parser.add_argument('--top-k',
                        type=int,
                        help='Top-k sampling. Larger = more variety.',
                        default=TTS_TOP_K)
    parser.add_argument('--repetition-penalty',
                        type=float,
                        help='Penalty against repeated tokens; higher curbs '
                             'monotone/looping delivery.',
                        default=TTS_REPETITION_PENALTY)

    parser.add_argument('-i', '--interactive',
                        action='store_true',
                        default=False,
                        help='interactive mode')
    parser.add_argument('-p', '--play',
                        action='store_true',
                        default=False,
                        help='Play through speakers instead of writing a file '
                             '(non-interactive default is to write a file)')
    parser.add_argument('-f', '--file',
                        nargs='?',
                        const=True,
                        help='Output file name/path (default: write into the '
                             'output folder)')
    parser.add_argument('-o', '--folder',
                        nargs='?',
                        const=True,
                        help='Folder to store output files (default: output/audiobooks)')
    parser.add_argument('-c', '--concurrency',
                        type=int,
                        default=1,
                        help='Number of concurrent speech generation tasks')
    parser.add_argument('-r', '--ref-audio',
                        type=Path,
                        default=TTS_REF_AUDIO)
    parser.add_argument('-t', '--ref-text',
                        type=str,
                        default=TTS_REF_TEXT)
    parser.add_argument("target",
                        type=text_factory,
                        help="either local file, URL or text to convert to speech",
                        nargs='?')
    parser.add_argument('-v', '--voice',
                        type=str,
                        default=None,
                        help='Voice name (e.g., crudo, zoram). If not set, a '
                             'voice matching the detected language of the text '
                             'is picked (falling back to the TTS_VOICE env var).')
    parser.add_argument('--intro',
                        type=str,
                        default=None,
                        help='Musical intro (entradilla) prepended before the text. '
                             'Pass a clip name from config.yaml `clips:`, "random", '
                             'or "false"/"none" to disable. Defaults to a random clip.')
    parser.add_argument('--no-intro',
                        action='store_true',
                        default=False,
                        help='Disable the musical intro (entradilla).')

    args = parser.parse_args()

    errors = []
    if args.file and not args.target:
        errors.append(
            "--file requires a target to read (local file, text or URL)")
    if args.ref_audio:
        if not os.path.isfile(args.ref_audio):
            errors.append(f"--ref-audio file not found: {args.ref_audio}")
        if not args.ref_text:
            errors.append("--ref-audio requires --ref-text")
    if not args.interactive and not args.target:
        errors.append("if not --interactive then a [target] is required")
    if errors:
        errors_body = (
                "\n".join(f"  ⚠️   {error}" for error in errors)
                + '\n——————config—————\n'
                + yaml.dump(vars(args))
                + '———————————————————'
        )
        logger.error(f"Error(s) in command line arguments:\n{errors_body}")
        parser.print_help()
        sys.exit(1)

    return args


def _main():
    cli_args = get_cli_args()
    gen_args = {}
    if cli_args.temperature is not None:
        gen_args['temperature'] = cli_args.temperature
    if cli_args.top_p is not None:
        gen_args['top_p'] = cli_args.top_p
    if cli_args.top_k is not None:
        gen_args['top_k'] = cli_args.top_k
    if cli_args.repetition_penalty is not None:
        gen_args['repetition_penalty'] = cli_args.repetition_penalty

    if cli_args.ref_audio:
        gen_args['ref_audio'] = cli_args.ref_audio
    if cli_args.ref_text:
        gen_args['ref_text'] = cli_args.ref_text

    # Fail fast on an unknown --voice, before any model loading or downloading.
    if cli_args.voice:
        try:
            resolve_voice(cli_args.voice)
        except KeyError as err:
            logger.error(str(err))
            sys.exit(1)

    def voice_args(text: str) -> dict:
        """Generation args for ``text``, with its voice resolved.

        An explicit --voice always wins, then --ref-audio, then a random voice
        speaking the language detected in ``text`` (voices with no/empty `lang`
        in config.yaml are explicit-only, so they're skipped), then the
        TTS_VOICE env var, then the model default. ``text`` is always the
        already-extracted body — a URL or file path target is resolved into
        text first, so detection never runs on the locator itself.
        """
        if not cli_args.voice and 'ref_audio' in gen_args:
            return gen_args
        return {**gen_args, **voice_gen_args(cli_args.voice, text)}

    # Resolve the musical intro (entradilla). Defaults to a random clip; disable
    # with --no-intro or --intro false/none.
    from src.core.config import resolve_intro
    intro_spec = False if cli_args.no_intro else cli_args.intro
    try:
        intro_clip = resolve_intro(intro_spec)
    except (KeyError, FileNotFoundError) as err:
        logger.error(str(err))
        sys.exit(1)

    # choose callable if play or audiobook
    if cli_args.interactive:
        logger.info("🔄  Starting interactive mode")
        while True:
            try:
                raw_text = input(">>> ")
                text, _metadata = text_factory(raw_text)
                try:
                    speech(text=text, model_name=TTS_MODEL,
                           **voice_args(text))
                except KeyboardInterrupt:
                    logger.info('🛑  Stopped')
            except (RuntimeError, TalkError) as rte:
                logger.error(rte)
        return

    if cli_args.play:
        text, _metadata = cli_args.target
        speech(text=text, model_name=TTS_MODEL,
               intro_clip=intro_clip,
               intro_title=getattr(_metadata, "title", None),
               **voice_args(text))
        return

    # Non-interactive default: write an audiobook file.
    if isinstance(cli_args.file, str) and cli_args.file.startswith("/") and cli_args.folder:
        raise RuntimeError("You set an absolute file path and a folder, which is ambiguous. "
                           "Please use either --file or --folder. Or use a file name to be "
                           "created in the output folder.")
    audiobook_args: dict[str, Any] = {}
    if isinstance(cli_args.file, str):
        audiobook_args["output_file"] = cli_args.file
    if isinstance(cli_args.folder, str):
        audiobook_args["output_dir"] = cli_args.folder
    # Fall back to the configured default output folder when neither an explicit
    # output file nor folder is given. URL-sourced targets (synthesized news)
    # go to PODCAST_OUTPUT_PATH (default output/podcasts); everything else to
    # TTS_OUTPUT_PATH (default output/audiobooks).
    if "output_file" not in audiobook_args and "output_dir" not in audiobook_args:
        _text, _metadata = cli_args.target
        if getattr(_metadata, "url", None):
            # Audiobookshelf podcast libraries only scan items that live in their
            # own sub-folder; loose files at the library root are ignored. Group
            # each article as an episode under a per-show folder (the site).
            show = safe_filename(_metadata.album_artist or _metadata.album
                                 or _metadata.publisher or "Podcast")
            audiobook_args["output_dir"] = str(PODCAST_OUTPUT_PATH / show)
        else:
            audiobook_args["output_dir"] = str(TTS_OUTPUT_PATH)

    text, metadata = cli_args.target
    audiobook(
        text=text, model_name=TTS_MODEL, metadata=metadata,
        intro_clip=intro_clip, intro_title=metadata.title,
        **audiobook_args, **voice_args(text))


def main():
    try:
        _main()
    except KeyboardInterrupt:
        signal(SIGINT, SIG_IGN)  # Kill underlying processes (sounddevice)
        sys.exit(0)


if __name__ == "__main__":
    main()
