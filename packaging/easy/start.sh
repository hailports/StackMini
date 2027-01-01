#!/bin/sh
# Double-click to open hailports. The first run sets up its own Python in one
# folder and changes nothing else on this computer. Every download is checked.
set -eu

UV=0.14.0
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
system=$(uname -s)
machine=$(uname -m)

if [ "$system" = Darwin ]; then
  app="$HOME/Library/Application Support/hailports/app"
  # A terminal running under Rosetta reports the wrong chip.
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] && machine=arm64
else
  app="${XDG_DATA_HOME:-$HOME/.local/share}/hailports/app"
fi
app=${HAILPORTS_APP_DIR:-$app}

stop() {
  echo
  echo "$1"
  if [ -t 0 ]; then printf 'Press Return to close. '; read -r _ || true; fi
  exit 1
}

case "$system-$machine" in
  Darwin-arm64) name=uv-aarch64-apple-darwin sum=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1 ;;
  Darwin-x86_64) name=uv-x86_64-apple-darwin sum=07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45 ;;
  Linux-x86_64) name=uv-x86_64-unknown-linux-gnu sum=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
  Linux-aarch64|Linux-arm64) name=uv-aarch64-unknown-linux-gnu sum=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;;
  *) stop "hailports does not run on this kind of computer yet ($system $machine)." ;;
esac

digest() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d ' ' -f 1
  else shasum -a 256 "$1" | cut -d ' ' -f 1; fi
}

files="$here/files"
[ -d "$files" ] || files="$app/files"
set_wheel() { for wheel in "$files"/hailports_appliance-*.whl; do :; done; }
set_wheel
[ -f "$wheel" ] && [ -f "$files/requirements.txt" ] || stop "Some hailports files are missing. Unzip the whole download first, then open this file from the unzipped folder."

stamp=$(digest "$wheel" | cut -c 1-12)
venv="$app/venv-$stamp"

if [ ! -f "$venv/ready" ]; then
  echo "Setting up hailports. This happens once and takes a minute or two."
  mkdir -p "$app"
  export UV_PYTHON_INSTALL_DIR="$app/python" UV_CACHE_DIR="$app/cache" UV_NO_CONFIG=1
  if [ ! -x "$app/uv-$UV" ]; then
    command -v curl >/dev/null 2>&1 || stop "This computer needs curl first. Install it with your package manager, then open this file again."
    work=$(mktemp -d "$app/get.XXXXXX")
    curl -fL --proto '=https' --tlsv1.2 --retry 3 --progress-bar -o "$work/uv.tar.gz" \
      "https://github.com/astral-sh/uv/releases/download/$UV/$name.tar.gz" \
      || { rm -rf "$work"; stop "The download stopped. Check the internet connection, then open this file again."; }
    [ "$(digest "$work/uv.tar.gz")" = "$sum" ] || { rm -rf "$work"; stop "A downloaded file did not match its published fingerprint, so nothing was installed. Try again later."; }
    tar -xzf "$work/uv.tar.gz" -C "$work"
    mv "$work/$name/uv" "$app/uv-$UV"
    rm -rf "$work"
  fi
  uv="$app/uv-$UV"
  rm -rf "$venv"
  "$uv" venv --quiet --python 3.12 --managed-python "$venv" \
    && "$uv" pip install --quiet --python "$venv/bin/python" --require-hashes --only-binary :all: -r "$files/requirements.txt" \
    && "$uv" pip install --quiet --python "$venv/bin/python" --no-deps --offline "$wheel" \
    || stop "Setup could not finish. Check the internet connection and free disk space, then open this file again."
  rm -rf "$app/cache"
  if [ "$files" != "$app/files" ]; then
    rm -rf "$app/files"
    mkdir -p "$app/files"
    cp "$wheel" "$files/requirements.txt" "$app/files/"
  fi
  # A copy that stays after the download folder is deleted.
  cp "$0" "$app/start.sh.new" && chmod 755 "$app/start.sh.new" && mv "$app/start.sh.new" "$app/start.sh"
  if [ -z "${HAILPORTS_NO_SHORTCUT:-}" ]; then
    if [ "$system" = Darwin ]; then
      mkdir -p "$HOME/Applications"
      printf '#!/bin/sh\nexec "$HOME/Library/Application Support/hailports/app/start.sh"\n' > "$HOME/Applications/hailports.command"
      chmod 755 "$HOME/Applications/hailports.command"
    else
      menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
      mkdir -p "$menu"
      printf '[Desktop Entry]\nType=Application\nName=hailports\nComment=AI on this computer\nExec="%s/start.sh"\nTerminal=true\nCategories=Utility;\n' "$app" > "$menu/hailports.desktop"
    fi
  fi
  : > "$venv/ready"
fi

"$venv/bin/python" -m hailports open "$@" || stop "hailports did not open. Restart the computer, then try again."
for old in "$app"/venv-*; do [ "$old" = "$venv" ] || rm -rf "$old"; done
