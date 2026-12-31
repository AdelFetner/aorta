#!/bin/sh
# Tests, builds, tags and publishes the version in package.blood:
#   packaging/release.sh          says what it would publish, and builds it
#   packaging/release.sh publish  does it
# The notes are that version's section of CHANGELOG.md.
set -eu
cd "$(dirname "$0")/.."
die() { echo "release: $*" >&2; exit 1; }
version=$(sed -n 's/^    version: "\(.*\)"$/\1/p' package.blood)
tag=v$version

[ -z "$(git status --porcelain)" ] || die "there are uncommitted changes"
git fetch -q origin main --tags
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || die "this is not the main branch as it is on GitHub"
! git rev-parse -q --verify "refs/tags/$tag" >/dev/null || die "$tag exists already; raise the version in package.blood and src/main.blood"
notes=$(awk -v v="$version" '/^## /{on=($2==v)} on&&!/^## /' CHANGELOG.md)
[ -n "$notes" ] || die "CHANGELOG.md has nothing about $version"

blood test
blood build aorta.main -o build/aorta
[ "$(build/aorta --version)" = "aorta $version" ] || die "src/main.blood says $(build/aorta --version), and package.blood $version"
"${PYTHON:-python3}" tests/e2e.py build/aorta
packaging/build.sh
echo "$notes"
[ "${1:-}" = publish ] || { echo "release: $tag is ready; run it again with 'publish'"; exit 0; }

git tag -a "$tag" -m "aorta $version"
git push origin "$tag"
gh release create "$tag" dist/* --verify-tag --latest --title "aorta $version" --notes "$notes"
