"""Best-effort naming for interactive multiplexer sessions."""

import json
import os
import re
import subprocess
from contextlib import contextmanager

TITLE = "runner-top"


def _run(*args):
    try:
        return subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=0.5,
            check=True,
            text=True,
        ).stdout.rstrip("\n")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _herdr_label(tab):
    try:
        data = json.loads(_run("herdr", "tab", "get", tab) or "{}")
        return data["result"]["tab"]["label"]
    except (ValueError, KeyError, TypeError):
        return None


def _tmux(pane):
    # Use the originating pane, never the client's currently focused window.
    info = _run(
        "tmux",
        "display-message",
        "-p",
        "-t",
        pane,
        "#{window_id} #{automatic-rename} #{window_name}",
    )
    fields = info.split(" ", 2) if info else []
    if len(fields) != 3 or not re.fullmatch(r"@[0-9]+", fields[0]):
        return None
    window, auto, name = fields
    if _run("tmux", "rename-window", "-t", window, TITLE) is None:
        return None

    def restore():
        if (
            _run("tmux", "display-message", "-p", "-t", window, "#{window_name}")
            != TITLE
        ):
            return
        if auto == "1":
            _run("tmux", "set-option", "-w", "-t", window, "automatic-rename", "on")
        else:
            # rename-window expands tmux formats, even in a literal argv entry.
            _run("tmux", "rename-window", "-t", window, "--", name.replace("#", "##"))

    return restore


def _rename(read, command):
    old = read()
    if _run(*command, TITLE) is None:
        return None

    def restore():
        if isinstance(old, str) and read() == TITLE:
            _run(*command, old)

    return restore


def _desktop_tab(terminal):
    """Herdr Desktop uses the tab position as the name of an unnamed tab."""
    try:
        data = json.loads(_run("herdr-app", "ls") or "{}")
        for space in data["spaces"]:
            if space.get("machine"):
                continue
            for index, tab in enumerate(space["tabs"], 1):
                if any(p["terminal"] == terminal for p in tab["terminals"]):
                    key, name = tab["id"], tab["name"]
                    if isinstance(key, str) and key and isinstance(name, str):
                        return key, "" if name == str(index) else name
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return None


def _desktop_rename(key, name):
    args = json.dumps({"id": key, "name": name})
    return _run("herdr-app", "do", "tab.rename", args)


def _set_title(stream):
    env = os.environ
    pane = env.get("TMUX_PANE", "")
    tab = env.get("HERDR_TAB_ID")
    window = env.get("WINDOW", "")
    if env.get("TMUX") and re.fullmatch(r"%[0-9]+", pane):
        return _tmux(pane)
    if env.get("STY") and window.isdecimal():
        screen = ("screen", "-S", env["STY"], "-p", window)
        return _rename(lambda: _run(*screen, "-Q", "title"), (*screen, "-X", "title"))
    if env.get("HERDR_ENV") == "1" and tab and not tab.startswith("-"):
        return _rename(lambda: _herdr_label(tab), ("herdr", "tab", "rename", tab))
    if env.get("HC_TERMINAL_ID"):

        def title(value):
            stream.write(f"\033]2;{value}\007")
            stream.flush()

        title(TITLE)
        terminal = env["HC_TERMINAL_ID"]
        tab_info = _desktop_tab(terminal)
        if tab_info and _desktop_rename(tab_info[0], TITLE) is None:
            tab_info = None

        def restore():
            title("")
            if tab_info and _desktop_tab(terminal) == (tab_info[0], TITLE):
                _desktop_rename(*tab_info)

        return restore
    return None


@contextmanager
def tab_title(stream):
    restore = _set_title(stream)
    try:
        yield
    finally:
        if restore:
            restore()
