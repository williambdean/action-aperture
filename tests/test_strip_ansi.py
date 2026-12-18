"""Tests for ANSI stripping, including literal ESC marker sequences."""

from aperture.parsers.pytest import strip_ansi


def test_strip_ansi_removes_real_escape_sequences() -> None:
    text = "\x1b[33mwarning summary\x1b[0m"
    assert strip_ansi(text) == "warning summary"


def test_strip_ansi_removes_literal_marker_sequences() -> None:
    """GitHub log archives sometimes carry ESC as the literal two-character
    sequence '^['. --no-ansi output must be clean for those logs too."""
    text = "^[[33m========== 1743 passed^[[0m, ^[[33m^[[1m13 skipped^[[0m"
    assert strip_ansi(text) == "========== 1743 passed, 13 skipped"


def test_strip_ansi_keeps_carets_outside_marker_grammar() -> None:
    """A caret that is not part of a CSI-shaped marker stays untouched."""
    text = "value < ^[expected and 100%^[ done"
    assert strip_ansi(text) == text
