#!/bin/sh
# Builds what a release consists of, into dist/. Needs Blood, and for arm64 a cross compiler:
#   apt install gcc-aarch64-linux-gnu
# To publish them, which is up to whoever owns the repository: gh release create v$VERSION dist/*
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n 's/^    version: "\(.*\)"$/\1/p' package.blood)
rm -rf dist && mkdir dist

one() { # name, triple, cpu, strip
    dir=dist/aorta-$version-$1
    mkdir "$dir"
    # The oldest CPU it has to run on: the compiler's own choice crashes on a Raspberry Pi 4.
    BLOOD_CPU=$3 blood build aorta.main --target "$2" -o "$dir/aorta"
    "$4" "$dir/aorta"
    cp -r README.md examples docs/config.md packaging/aorta.service "$dir"
    [ ! -e LICENSE ] || cp LICENSE "$dir"
    rm -rf "$dir/examples/__pycache__"
    # The same files give the same archive.
    tar -C dist --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 -cf - "aorta-$version-$1" | gzip -9n > "$dir.tar.gz"
    rm -r "$dir"
}

one linux-x64 x86_64-unknown-linux-gnu generic strip
one linux-arm64 aarch64-unknown-linux-gnu cortex-a53 aarch64-linux-gnu-strip
cp packaging/install.sh dist/
cd dist && sha256sum -- *.tar.gz > SHA256SUMS && cat SHA256SUMS
