import logging
from typing import Never

import structlog
from rich.console import Console
from rich.errors import MarkupError
from rich.markup import escape
from structlog.typing import EventDict

__all__ = ["logger", "escape"]

_stdout = Console(highlight=False)
_stderr = Console(stderr=True, highlight=False)

_LEVEL_STYLES = {
    "debug": "italic cyan",
    "info": "",
    "warning": "bold yellow",
    "error": "bold red",
    "critical": "bold red",
}


def _render(_: object, method: str, event_dict: EventDict) -> Never:
    console = _stderr if method in ("error", "critical") else _stdout
    style = _LEVEL_STYLES.get(method, "")
    try:
        console.print(event_dict["event"], style=style)
    except MarkupError:
        # stray "[/x]" in unescaped dynamic text must never break logging
        console.print(event_dict["event"], style=style, markup=False)
    raise structlog.DropEvent


structlog.configure(
    processors=[_render],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)

# Messages accept rich markup, e.g. "[bold]x[/]"; use escape() on dynamic text.
logger = structlog.get_logger("talk")
