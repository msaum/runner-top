#!/bin/sh
set -eu

usage() {
    echo 'Usage: ./install.sh [--install-uv]'
    echo 'Install or update runner-top for this user. --install-uv downloads uv from Astral if missing.'
}

case "$*" in
    '') bootstrap=no ;;
    --install-uv) bootstrap=yes ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac

# The process invoking this script may differ from the login shell.
parent=$(ps -p "$PPID" -o comm= 2>/dev/null | awk '{print $1}')
parent=${parent##*/}
case "${parent#-}" in
    bash|zsh|fish|sh|dash|ksh|nu|tcsh|csh) shell=${parent#-} ;;
    *)
        shell=${SHELL:-}
        shell=${shell##*/}
        ;;
esac

CDPATH='' cd -P "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/uv.sh" "$tmp/demo.png"; rmdir "$tmp"' EXIT
echo '[1/3] Checking for uv...'
uv=$(command -v uv || true)
if [ -z "$uv" ]; then
    uv="$HOME/.local/bin/uv"
    if [ ! -x "$uv" ]; then
        if [ "$bootstrap" = no ]; then
            echo 'Install uv from https://docs.astral.sh/uv/getting-started/installation/ or rerun ./install.sh --install-uv.' >&2
            exit 1
        fi
        echo 'Installing uv first. runner-top will install next.'
        if [ -t 2 ]; then
            set -- --progress-bar
        else
            set -- --silent --show-error
        fi
        curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fL --max-time 120 \
            "$@" https://astral.sh/uv/install.sh -o "$tmp/uv.sh" || {
            status=$?
            echo 'Could not download the uv installer from Astral.' >&2
            exit "$status"
        }
        if [ ! -s "$tmp/uv.sh" ]; then
            echo 'The downloaded uv installer was empty.' >&2
            exit 1
        fi
        UV_INSTALL_DIR="$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh "$tmp/uv.sh"
        if [ ! -f "$uv" ] || [ ! -x "$uv" ]; then
            printf 'The uv installer did not create an executable at %s.\n' "$uv" >&2
            exit 1
        fi
    fi
fi

bin=$("$uv" tool dir --bin)
target=$bin/runner-top
set -- tool install --reinstall-package runner-top
# Only replace a legacy link pointing at this checkout. Let uv manage its own links.
if [ -L "$target" ] && [ "$(readlink "$target")" = "$PWD/runner-top" ]; then
    set -- "$@" --force
fi
echo '[2/3] Installing runner-top and its dependencies. The first download may take a few minutes.'
"$uv" "$@" '.[graphics]'
echo '[3/3] Checking the installed command and rendering an offline chart...'
"$target" --help >/dev/null || {
    status=$?
    printf 'Verification failed for %s --help (exit %s).\n' "$target" "$status" >&2
    exit "$status"
}
preview=$tmp/demo.png
"$target" --demo --png "$preview" >/dev/null || {
    status=$?
    printf 'Verification failed for %s --demo --png (exit %s).\n' "$target" "$status" >&2
    exit "$status"
}
if [ ! -s "$preview" ]; then
    echo 'Verification failed. The offline chart was missing or empty.' >&2
    exit 1
fi
printf 'Installed %s\n' "$target"

found=$(command -v runner-top || true)
if [ -z "$found" ] || ! [ "$found" -ef "$target" ]; then
    if [ -n "$found" ]; then
        printf 'Another runner-top comes first on PATH (%s).\n' "$found"
    fi
    # Quote custom directories, including spaces and apostrophes.
    dir=$(printf '%s' "$bin" | sed "s/'/'\\\\''/g")
    case "$shell" in
        fish) printf "Run once in fish:\n  fish_add_path -m '%s'\n" "$dir" ;;
        nu) printf "Add to your Nushell config.nu:\n  \$env.PATH = (\$env.PATH | prepend r#'%s'#)\n" "$bin" ;;
        csh|tcsh) printf "Add to ~/.%src:\n  setenv PATH '%s':\$PATH\n" "$shell" "$dir" ;;
        *)
            case "$shell" in
                zsh) rc=${ZDOTDIR:-$HOME}/.zshrc ;;
                bash)
                    rc=$HOME/.bashrc
                    if [ "$(uname -s)" = Darwin ]; then
                        rc=$HOME/.bash_profile
                        # Preserve the login file Bash already reads.
                        for file in .bash_profile .bash_login .profile; do
                            if [ -r "$HOME/$file" ]; then
                                rc=$HOME/$file
                                break
                            fi
                        done
                    fi
                    ;;
                sh|dash|ksh) rc=$HOME/.profile ;;
                *) rc='your shell startup file' ;;
            esac
            printf "Run now and add to %s for future shells:\n  export PATH='%s':\"\$PATH\"\n" "$rc" "$dir"
            ;;
    esac
fi
echo 'Try runner-top --demo for an offline preview.'
if ! command -v gh >/dev/null 2>&1; then
    echo 'For live data, install GitHub CLI from https://cli.github.com/ and run gh auth login.'
fi
