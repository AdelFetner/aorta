#!/bin/sh
# Installs aorta from GitHub releases:
#   curl -fsSL https://github.com/AdelFetner/aorta/releases/latest/download/install.sh | sh
# As root it also sets up a systemd service, with its configuration in /etc/aorta/aorta.toml.
# AORTA_VERSION picks a version, and AORTA_FROM a folder or address with the files of a release.
set -eu

say() { echo "aorta: $*"; }
die() { echo "aorta: $*" >&2; exit 1; }

[ "$(uname -s)" = Linux ] || die "there are only Linux builds; on macOS, build it with Blood"
case $(uname -m) in
    x86_64) arch=x64 ;;
    aarch64) arch=arm64 ;;
    *) die "there is no build for $(uname -m)" ;;
esac

from=${AORTA_FROM:-https://github.com/AdelFetner/aorta/releases/${AORTA_VERSION:+download/v$AORTA_VERSION}}
[ -n "${AORTA_FROM:-}${AORTA_VERSION:-}" ] || from=${from}latest/download
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
get() {
    case $from in
        http*) curl -fsSL "$from/$1" -o "$tmp/$1" ;;
        *) cp "$from/$1" "$tmp/$1" ;;
    esac || die "cannot get $1 from $from"
}

get SHA256SUMS
file=$(sed -n "s/^[0-9a-f]*  \(aorta-.*-linux-$arch\.tar\.gz\)$/\1/p" "$tmp/SHA256SUMS")
[ -n "$file" ] || die "that release has no build for $arch"
get "$file"
(cd "$tmp" && grep "  $file\$" SHA256SUMS | sha256sum -c - >/dev/null) || die "$file does not match its checksum"
tar -xzf "$tmp/$file" -C "$tmp"
new=$tmp/${file%.tar.gz}
"$new/aorta" --version >/dev/null 2>&1 || die "it does not run from $tmp; it needs glibc 2.34 or newer (Debian 12, Ubuntu 22.04). If $tmp is mounted noexec, set TMPDIR to another folder"

if [ "$(id -u)" != 0 ]; then
    mkdir -p "$HOME/.local/bin"
    install -m 755 "$new/aorta" "$HOME/.local/bin/aorta"
    say "installed $("$new/aorta" --version | cut -d' ' -f2) in ~/.local/bin"
    exit
fi

install -m 755 "$new/aorta" /usr/local/bin/aorta
say "installed $(/usr/local/bin/aorta --version | cut -d' ' -f2) in /usr/local/bin"
[ -d /run/systemd/system ] || { say "there is no systemd here, so start it yourself: aorta /path/to/aorta.toml"; exit 0; }
id aorta >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin aorta
install -d -m 755 /etc/aorta
if [ ! -e /etc/aorta/aorta.toml ]; then
    cat > /etc/aorta/aorta.toml <<'TOML'
# Everything that can go here: https://github.com/AdelFetner/aorta/blob/main/docs/config.md
[mqtt]
listen = "127.0.0.1:1883"

[http]
listen = "127.0.0.1:8080"

[spool]
dir = "/var/lib/aorta"
TOML
    # It may come to hold passwords.
    chown root:aorta /etc/aorta/aorta.toml
    chmod 640 /etc/aorta/aorta.toml
fi
install -m 644 "$new/aorta.service" /etc/systemd/system/aorta.service
systemctl daemon-reload
systemctl enable aorta >/dev/null 2>&1
systemctl restart aorta
say "running; the dashboard is at http://127.0.0.1:8080, and the configuration in /etc/aorta/aorta.toml"
say "after a change: systemctl reload aorta"
