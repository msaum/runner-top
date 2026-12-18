"""Plain text for terminal fields supplied by external sources."""

from rich.cells import cell_len, set_cell_size


def clean(s):
    return "".join(c if c.isprintable() else " " for c in str(s))


def middle_ellipsis(value, width):
    """Keep the start and distinguishing suffix within a terminal cell budget."""
    if cell_len(value) <= width:
        return value
    if width <= 2:
        return "…" if width > 0 else ""
    prefix = width // 3
    suffix = width - prefix - 1
    return set_cell_size(value, prefix) + "…" + set_cell_size(value[::-1], suffix)[::-1]
