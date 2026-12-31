#!/bin/sh
# Writes the notices of what is compiled into aorta: AWS-LC, and Blood's runtime and libraries.
# usage: notices.sh AWSLC_LICENSES_DIR BLOOD_CHECKOUT > THIRD-PARTY-NOTICES.txt
set -eu
rule() { printf '\n================================================================================\n%s\n================================================================================\n\n' "$1"; }
echo "The aorta program contains software by others. These are their notices and licences."
for f in "$1"/*; do rule "AWS-LC: $(basename "$f")"; cat "$f"; done
rule "Blood, its runtime and standard library"; cat "$2/LICENSE"
rule "What Blood itself is built from. Not all of it ends up in aorta"; cat "$2/THIRD-PARTY-NOTICES.md"
rule "Unicode data"; cat "$2/UNICODE-LICENSE.txt"
