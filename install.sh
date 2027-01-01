#!/usr/bin/env bash
# Niura Gmail one-line Linux installer.
# Downloads a GitHub release archive, verifies its SHA-256, installs it with the
# deterministic app version manager, and writes launchers into ~/.local/bin.
set -euo pipefail

REPO="tonhabits/niura-gmail"
NIURA_HOME="${NIURA_HOME:-$HOME/.niura-gmail}"
NIURA_BIN_DIR="${NIURA_BIN_DIR:-$HOME/.local/bin}"
VERSION="${NIURA_VERSION:-}"

fail() {
  echo "install.sh: $*" >&2
  exit 1
}

command -v python3 >/dev/null 2>&1 || fail "python3 is required (3.9+)"
case "$(uname -s)" in
  Linux) ;;
  *) fail "this installer supports Linux x86_64; use the Windows zip on Windows" ;;
esac
case "$(uname -m)" in
  x86_64|amd64) ;;
  *) fail "unsupported architecture: $(uname -m) (release assets are x86_64)" ;;
esac

fetch() {
  local url="$1" out="$2"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --retry 3 -o "$out" "$url"
  elif command -v wget >/dev/null 2>&1; then
    wget -q -O "$out" "$url"
  else
    fail "curl or wget is required"
  fi
}

if [ -z "$VERSION" ]; then
  if command -v curl >/dev/null 2>&1; then
    latest_url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" || true)"
    VERSION="${latest_url##*/v}"
  elif command -v wget >/dev/null 2>&1; then
    latest_url="$(wget -qO- --max-redirect=0 "https://github.com/$REPO/releases/latest" 2>&1 | sed -n 's/.*Location: *//p' | tr -d '\r' | tail -1 || true)"
    VERSION="${latest_url##*/v}"
  fi
fi
if [ -z "$VERSION" ] || ! printf '%s' "$VERSION" | grep -Eq '^[A-Za-z0-9._+-]+$'; then
  fail "could not resolve latest version; pass NIURA_VERSION=<version>"
fi

mkdir -p "$NIURA_HOME" "$NIURA_BIN_DIR"
NIURA_HOME="$(cd "$NIURA_HOME" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

base="niura-gmail-${VERSION}-linux-x86_64.tar.gz"
release_url="https://github.com/$REPO/releases/download/v${VERSION}"
echo "install.sh: downloading ${base} ..."
fetch "${release_url}/${base}" "${tmp}/${base}"
fetch "${release_url}/${base}.sha256" "${tmp}/${base}.sha256"

if command -v sha256sum >/dev/null 2>&1; then
  (cd "$tmp" && sha256sum -c "${base}.sha256" >/dev/null) || fail "sha256 verification failed"
elif command -v shasum >/dev/null 2>&1; then
  (cd "$tmp" && shasum -a 256 -c "${base}.sha256" >/dev/null) || fail "sha256 verification failed"
else
  fail "sha256sum or shasum is required to verify the download"
fi
echo "install.sh: sha256 OK"

tar -xzf "${tmp}/${base}" -C "$tmp"
app="${tmp}/niura-gmail-${VERSION}/bin/niura-gmail"
[ -f "$app" ] || fail "release archive missing bin/niura-gmail"

python3 "$app" --home "$NIURA_HOME" versions install --archive "${tmp}/${base}" --force >/dev/null
current="$NIURA_HOME/versions/current"
[ -e "$current/bin/niura-gmail" ] || fail "version manager did not activate v${VERSION}"

write_wrapper() {
  local name="$1"
  cat > "${NIURA_BIN_DIR}/${name}" <<WRAPPER
#!/usr/bin/env bash
export NIURA_HOME="\${NIURA_HOME:-${NIURA_HOME}}"
exec python3 "${current}/bin/${name}" "\$@"
WRAPPER
  chmod +x "${NIURA_BIN_DIR}/${name}"
}
write_wrapper niura-gmail
write_wrapper niura-gmaild
write_wrapper niura-gmail-ctl
write_wrapper niura-gmail-app
write_wrapper niura-gmail-desktop

current_real="$(cd "$current" && pwd -P)"
data_dir="${XDG_DATA_HOME:-$HOME/.local/share}"
icon_root="${data_dir}/icons/hicolor"
apps_dir="${data_dir}/applications"
install_icon() {
  local src="$1" dst="$2"
  [ -f "$src" ] || return 0
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  chmod 644 "$dst"
}
install_icon "${current_real}/docs/assets/icon-256.png" "${icon_root}/256x256/apps/niura-gmail.png"
install_icon "${current_real}/docs/assets/icon-512.png" "${icon_root}/512x512/apps/niura-gmail.png"
install_icon "${current_real}/docs/assets/icon.svg" "${icon_root}/scalable/apps/niura-gmail.svg"
install_icon "${current_real}/docs/assets/icon.ico" "${icon_root}/256x256/apps/niura-gmail.ico"
desktop_src="${current_real}/packaging/linux/niura-gmail.desktop"
if [ -f "$desktop_src" ]; then
  mkdir -p "$apps_dir"
  sed "s|^Exec=.*|Exec=${NIURA_BIN_DIR}/niura-gmail-desktop|" "$desktop_src" > "${apps_dir}/niura-gmail.desktop"
  chmod 644 "${apps_dir}/niura-gmail.desktop"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "$icon_root" >/dev/null 2>&1 || true
  fi
fi

echo "install.sh: installed Niura Gmail v${VERSION} into ${NIURA_HOME}"
echo "  launchers: ${NIURA_BIN_DIR}/niura-gmail{,d,-ctl,-app,-desktop}"
echo "  desktop entry: ${apps_dir}/niura-gmail.desktop (icon niura-gmail)"
echo "  next:"
echo "    export NIURA_HOME=\"${NIURA_HOME}\""
echo "    export PATH=\"${NIURA_BIN_DIR}:\$PATH\""
echo "    niura-gmail oauth start --client-json /path/to/client_secret.json"
echo "    niura-gmail start"
