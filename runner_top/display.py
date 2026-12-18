"""Plain text for terminal fields supplied by external sources."""


def clean(s):
    return "".join(c if c.isprintable() else " " for c in str(s))
