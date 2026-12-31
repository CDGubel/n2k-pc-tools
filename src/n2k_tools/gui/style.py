"""Every colour the window uses, in one place, for a light and a dark theme.

Colour is never the only sign: each coloured state also shows as text (ERR,
FD BRS, the problem text, an empty name for undecoded frames), so the window
reads the same for colour-blind users and in a grey screenshot.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QPalette

CHANGE_FADE_S = 1.0     # how long a changed byte stays highlighted


@dataclass(frozen=True)
class Theme:
    error_text: QColor          # error frames, the error count
    error_row: QColor           # background of an error-frame row
    problem_text: QColor        # a decode problem: short frame, decode failed
    undecoded_text: QColor      # frames no decoder knew
    fd_tag: QColor              # FD / BRS / ESI in the Flags column
    changed_bg: QColor          # a changed byte, at the start of its fade
    ack_on_bg: QColor           # status bar label when listen-only is off
    ack_on_text: QColor


LIGHT = Theme(
    error_text=QColor("#B00020"), error_row=QColor("#FDE7EA"),
    problem_text=QColor("#9A6700"), undecoded_text=QColor("#6E7781"),
    fd_tag=QColor("#0550AE"), changed_bg=QColor("#FFD33D"),
    ack_on_bg=QColor("#FB8F44"), ack_on_text=QColor("#000000"),
)

DARK = Theme(
    error_text=QColor("#FF7B72"), error_row=QColor("#3D1A1E"),
    problem_text=QColor("#E3B341"), undecoded_text=QColor("#8B949E"),
    fd_tag=QColor("#79C0FF"), changed_bg=QColor("#9E6A03"),
    ack_on_bg=QColor("#BD561D"), ack_on_text=QColor("#FFFFFF"),
)


def is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.ColorRole.Window).lightness() < 128


def theme_for(palette: QPalette) -> Theme:
    """The theme that suits the system's colours."""
    return DARK if is_dark(palette) else LIGHT


def faded(color: QColor, age: float) -> QColor | None:
    """``color`` faded out over CHANGE_FADE_S seconds; None once gone."""
    if age < 0 or age >= CHANGE_FADE_S:
        return None
    c = QColor(color)
    c.setAlphaF(1.0 - age / CHANGE_FADE_S)
    return c
