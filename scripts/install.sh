#!/usr/bin/env sh
set -eu

REPO="kyoron2/handoff-browser"
CHECKSUMS_NAME="SHA256SUMS.txt"

usage() {
    cat <<'EOF'
Install or uninstall the standalone Handoff CLI on macOS and Linux.

Usage:
  curl -fsSL https://raw.githubusercontent.com/kyoron2/handoff-browser/main/scripts/install.sh | sh
  sh install.sh [options]

Options:
  --version <vX.Y.Z>      Install a specific release tag (default: latest)
  --local-archive <path>  Install from a local .tar.gz archive (offline mode)
  --install-dir <path>    Bundle directory (default: ~/.local/share/handoff-cli)
  --bin-dir <path>        Symlink directory (default: ~/.local/bin)
  --uninstall             Remove the installed CLI bundle and symlink
  --purge-data            With --uninstall, also delete Handoff local data
  -h, --help              Show this help message
EOF
}

fail() {
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

warn() {
    printf 'Warning: %s\n' "$1" >&2
}

assert_safe_dir() {
    _dir="$1"
    _label="$2"
    [ -n "$_dir" ] || fail "Refusing to modify empty $_label path."
    case "$_dir" in
        /|"$HOME"|"$HOME/"|".")
            fail "Refusing to modify protected directory as $_label: $_dir"
            ;;
    esac
}

default_data_dir() {
    if [ "$(uname -s)" = "Darwin" ]; then
        printf '%s/Library/Application Support/Handoff/data\n' "$HOME"
    else
        printf '%s/handoff/data\n' "${XDG_DATA_HOME:-$HOME/.local/share}"
    fi
}

detect_target() {
    _os="$(uname -s)"
    _arch="$(uname -m)"
    case "$_os" in
        Darwin) _os_tag="macos" ;;
        Linux) _os_tag="linux" ;;
        *) fail "Unsupported OS '$_os'. On Windows, use scripts/install.ps1." ;;
    esac
    case "$_arch" in
        arm64|aarch64) _arch_tag="arm64" ;;
        x86_64|amd64) _arch_tag="x64" ;;
        *) fail "Unsupported architecture '$_arch'." ;;
    esac
    _target="${_os_tag}-${_arch_tag}"
    case "$_target" in
        macos-arm64|macos-x64|linux-x64) printf '%s\n' "$_target" ;;
        *) fail "No standalone CLI release bundle published for target '$_target'." ;;
    esac
}

download_file() {
    _url="$1"
    _dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$_url" -o "$_dest"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$_dest" "$_url"
    else
        fail "Neither curl nor wget is available to download release files."
    fi
}

compute_sha256() {
    _file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$_file" | awk '{print tolower($1)}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$_file" | awk '{print tolower($1)}'
    else
        fail "Neither sha256sum nor shasum is available to verify SHA256 checksums."
    fi
}

lookup_sha256() {
    _sumfile="$1"
    _target_name="$2"
    awk -v target="$_target_name" '
        /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
        {
            hash = tolower($1)
            if (length(hash) != 64 || hash !~ /^[0-9a-f]+$/) next
            fname = $0
            sub(/^[0-9a-fA-F]+[[:space:]]+\*?/, "", fname)
            sub(/\r$/, "", fname)
            sub(/^\.\//, "", fname)
            if (fname == target) {
                print hash
                exit
            }
        }
    ' "$_sumfile"
}

verify_sha256() {
    _archive="$1"
    _expected="$2"
    _source="$3"
    [ -n "$_expected" ] || fail "SHA256 entry for '$(basename "$_archive")' not found in $_source."
    _actual="$(compute_sha256 "$_archive")"
    if [ "$_actual" != "$_expected" ]; then
        fail "SHA256 mismatch for $_archive (expected $_expected, got $_actual)."
    fi
    printf 'SHA256 verified (%s...).\n' "$(printf '%s' "$_actual" | cut -c1-12)"
}

main() {
    VERSION=""
    LOCAL_ARCHIVE=""
    INSTALL_DIR="${HOME}/.local/share/handoff-cli"
    BIN_DIR="${HOME}/.local/bin"
    UNINSTALL=0
    PURGE_DATA=0

    while [ "$#" -gt 0 ]; do
        case "$1" in
            --version)
                [ "$#" -ge 2 ] || fail "--version requires a value."
                VERSION="$2"
                shift 2
                ;;
            --local-archive)
                [ "$#" -ge 2 ] || fail "--local-archive requires a path."
                LOCAL_ARCHIVE="$2"
                shift 2
                ;;
            --install-dir)
                [ "$#" -ge 2 ] || fail "--install-dir requires a path."
                INSTALL_DIR="$2"
                shift 2
                ;;
            --bin-dir)
                [ "$#" -ge 2 ] || fail "--bin-dir requires a path."
                BIN_DIR="$2"
                shift 2
                ;;
            --uninstall)
                UNINSTALL=1
                shift
                ;;
            --purge-data)
                PURGE_DATA=1
                shift
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                fail "Unknown option: $1 (run with --help for usage)"
                ;;
        esac
    done

    if [ "$PURGE_DATA" -eq 1 ] && [ "$UNINSTALL" -ne 1 ]; then
        fail "--purge-data can only be used together with --uninstall."
    fi
    if [ "$UNINSTALL" -eq 1 ] && { [ -n "$VERSION" ] || [ -n "$LOCAL_ARCHIVE" ]; }; then
        fail "--uninstall cannot be combined with --version or --local-archive."
    fi

    INSTALL_DIR="${INSTALL_DIR%/}"
    BIN_DIR="${BIN_DIR%/}"
    assert_safe_dir "$INSTALL_DIR" "install-dir"
    assert_safe_dir "$BIN_DIR" "bin-dir"

    LINK_PATH="${BIN_DIR}/handoff"
    DATA_DIR="$(default_data_dir)"

    if [ "$UNINSTALL" -eq 1 ]; then
        if [ -L "$LINK_PATH" ]; then
            _link_target="$(readlink "$LINK_PATH" || true)"
            case "$_link_target" in
                "$INSTALL_DIR"|"$INSTALL_DIR"/*)
                    rm -f "$LINK_PATH"
                    printf 'Removed symlink: %s\n' "$LINK_PATH"
                    ;;
                *)
                    warn "Skipping symlink $LINK_PATH because it points to '$_link_target' (outside $INSTALL_DIR)."
                    ;;
            esac
        fi
        if [ -d "$INSTALL_DIR" ]; then
            rm -rf "$INSTALL_DIR"
            printf 'Removed directory: %s\n' "$INSTALL_DIR"
        else
            printf 'Handoff CLI directory not found (already removed): %s\n' "$INSTALL_DIR"
        fi
        if [ "$PURGE_DATA" -eq 1 ]; then
            assert_safe_dir "$DATA_DIR" "data-dir"
            if [ -d "$DATA_DIR" ]; then
                rm -rf "$DATA_DIR"
                printf 'Purged local data directory: %s\n' "$DATA_DIR"
            else
                printf 'Local data directory not found: %s\n' "$DATA_DIR"
            fi
        else
            printf 'Local data preserved at: %s\n' "$DATA_DIR"
        fi
        printf 'Handoff CLI uninstall complete.\n'
        exit 0
    fi

    TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/handoff-cli-install.XXXXXX")"
    STAGING_DIR=""
    BACKUP_DIR=""
    SWAPPED=0

    cleanup() {
        rm -rf "$TEMP_ROOT"
        if [ -n "$STAGING_DIR" ] && [ "$SWAPPED" -eq 0 ] && [ -d "$STAGING_DIR" ]; then
            rm -rf "$STAGING_DIR"
        fi
    }
    trap cleanup EXIT INT TERM

    if [ -n "$LOCAL_ARCHIVE" ]; then
        [ -f "$LOCAL_ARCHIVE" ] || fail "Local archive file not found: $LOCAL_ARCHIVE"
        ARCHIVE_PATH="$LOCAL_ARCHIVE"
        ARCHIVE_NAME="$(basename "$ARCHIVE_PATH")"
        ARCHIVE_DIR="$(cd "$(dirname "$ARCHIVE_PATH")" && pwd)"
        printf 'Installing Handoff CLI from local archive: %s\n' "$ARCHIVE_PATH"

        if [ -f "${ARCHIVE_PATH}.sha256" ]; then
            EXPECTED="$(lookup_sha256 "${ARCHIVE_PATH}.sha256" "$ARCHIVE_NAME")"
            verify_sha256 "$ARCHIVE_PATH" "$EXPECTED" "${ARCHIVE_PATH}.sha256"
        elif [ -f "${ARCHIVE_DIR}/${CHECKSUMS_NAME}" ]; then
            EXPECTED="$(lookup_sha256 "${ARCHIVE_DIR}/${CHECKSUMS_NAME}" "$ARCHIVE_NAME")"
            if [ -n "$EXPECTED" ]; then
                verify_sha256 "$ARCHIVE_PATH" "$EXPECTED" "${ARCHIVE_DIR}/${CHECKSUMS_NAME}"
            else
                warn "No matching entry for '$ARCHIVE_NAME' in ${ARCHIVE_DIR}/${CHECKSUMS_NAME}; continuing without checksum verification."
            fi
        else
            warn "No sibling .sha256 or SHA256SUMS.txt found for local archive; continuing without checksum verification."
        fi
    else
        TARGET="$(detect_target)"
        ASSET_NAME="handoff-cli-${TARGET}.tar.gz"
        if [ -z "$VERSION" ]; then
            BASE_URL="https://github.com/${REPO}/releases/latest/download"
            printf 'Downloading latest Handoff CLI (%s) from GitHub Releases...\n' "$ASSET_NAME"
        else
            case "$VERSION" in
                v*) TAG="$VERSION" ;;
                *) TAG="v${VERSION}" ;;
            esac
            BASE_URL="https://github.com/${REPO}/releases/download/${TAG}"
            printf 'Downloading Handoff CLI %s (%s) from GitHub Releases...\n' "$TAG" "$ASSET_NAME"
        fi
        ARCHIVE_PATH="${TEMP_ROOT}/${ASSET_NAME}"
        SUMS_PATH="${TEMP_ROOT}/${CHECKSUMS_NAME}"
        download_file "${BASE_URL}/${ASSET_NAME}" "$ARCHIVE_PATH"
        download_file "${BASE_URL}/${CHECKSUMS_NAME}" "$SUMS_PATH"
        EXPECTED="$(lookup_sha256 "$SUMS_PATH" "$ASSET_NAME")"
        verify_sha256 "$ARCHIVE_PATH" "$EXPECTED" "$CHECKSUMS_NAME"
    fi

    INSTALL_PARENT="$(dirname "$INSTALL_DIR")"
    mkdir -p "$INSTALL_PARENT"
    STAGING_DIR="${INSTALL_PARENT}/.handoff-cli-staging.$$"
    rm -rf "$STAGING_DIR"
    mkdir -p "$STAGING_DIR"

    printf 'Extracting archive...\n'
    tar -xzf "$ARCHIVE_PATH" -C "$STAGING_DIR"

    PAYLOAD_DIR="$STAGING_DIR"
    if [ ! -f "${PAYLOAD_DIR}/handoff" ]; then
        SUB_MATCH=""
        SUB_COUNT=0
        for _entry in "$STAGING_DIR"/*; do
            if [ -d "$_entry" ]; then
                SUB_MATCH="$_entry"
                SUB_COUNT=$((SUB_COUNT + 1))
            fi
        done
        if [ "$SUB_COUNT" -eq 1 ] && [ -f "${SUB_MATCH}/handoff" ]; then
            PAYLOAD_DIR="$SUB_MATCH"
        else
            fail "Archive layout invalid: handoff binary was not found in extracted bundle."
        fi
    fi

    chmod +x "${PAYLOAD_DIR}/handoff"

    if [ -e "$INSTALL_DIR" ]; then
        BACKUP_DIR="${INSTALL_PARENT}/.handoff-cli-old.$$"
        rm -rf "$BACKUP_DIR"
        mv "$INSTALL_DIR" "$BACKUP_DIR"
    fi

    if mv "$PAYLOAD_DIR" "$INSTALL_DIR"; then
        SWAPPED=1
    else
        if [ -n "$BACKUP_DIR" ] && [ -e "$BACKUP_DIR" ] && [ ! -e "$INSTALL_DIR" ]; then
            mv "$BACKUP_DIR" "$INSTALL_DIR" || true
        fi
        fail "Failed to move extracted bundle into $INSTALL_DIR."
    fi

    if [ -n "$BACKUP_DIR" ] && [ -e "$BACKUP_DIR" ]; then
        rm -rf "$BACKUP_DIR" || warn "Could not remove old backup directory $BACKUP_DIR."
    fi

    mkdir -p "$BIN_DIR"
    ln -sfn "${INSTALL_DIR}/handoff" "$LINK_PATH"

    INSTALLED_VER="$("${LINK_PATH}" --version 2>/dev/null || true)"

    printf '\nHandoff CLI installed successfully!\n'
    printf '  Location : %s -> %s/handoff\n' "$LINK_PATH" "$INSTALL_DIR"
    if [ -n "$INSTALLED_VER" ]; then
        printf '  Version  : %s\n' "$INSTALLED_VER"
    fi
    printf '  Data Dir : %s\n' "$DATA_DIR"

    case ":${PATH}:" in
        *":${BIN_DIR}:"*)
            printf '  PATH     : %s is already on PATH.\n' "$BIN_DIR"
            ;;
        *)
            printf '\nNote: %s is not currently in your PATH. Add this line to your shell profile (~/.zshrc or ~/.bashrc):\n' "$BIN_DIR"
            printf '  export PATH="%s:$PATH"\n' "$BIN_DIR"
            ;;
    esac

    printf '\nTry these commands in any directory:\n'
    printf '  handoff doctor\n'
    printf '  handoff ls\n'
    printf '  handoff install-mcp --prompt\n'
    printf '  handoff web\n'
}

main "$@"
