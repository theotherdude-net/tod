#!/bin/sh
# Run inside the clean Rust builder, after cargo build for the native target.
set -eu
out=/rks-notices
mkdir -p "$out/rust"
cargo tree --offline --locked --prefix none --no-dedupe -e normal,build \
    -f '{p}|{l}' > /tmp/rks-tree
LC_ALL=C sort -u /tmp/rks-tree > "$out/packages.txt"
test -s "$out/packages.txt"

while IFS='|' read -r package license; do
    test -n "$license" || { echo "Missing license metadata for $package" >&2; exit 1; }
    case "$package" in
        *" (/rks/crates/"*) continue ;;
    esac
    package=${package%" (proc-macro)"}
    name=${package% v*}-${package##* v}
    set -- "$CARGO_HOME"/registry/src/*/"$name"
    test "$#" -eq 1 && test -d "$1" || { echo "Missing source for $package" >&2; exit 1; }
    dest=$out/$name
    mkdir "$dest"
    (
        cd "$1"
        find . -type f \( -iname 'license*' -o -iname 'copying*' -o -iname 'notice*' \
            -o -iname 'copyright*' -o -iname 'unlicense*' \) -exec cp --parents '{}' "$dest/" ';'
        test -n "$(find "$dest" -type f -size +0c -print -quit)" || {
            echo "Missing notices for $package" >&2
            exit 1
        }
        if [ -f sqlite3/sqlite3.c ]; then
            sed -n '/The author disclaims copyright/,+6p' sqlite3/sqlite3.c > "$dest/SQLite.txt"
            test -s "$dest/SQLite.txt"
        fi
    )
done < "$out/packages.txt"

rustc --version > "$out/rust/version.txt"
docs=$(rustc --print sysroot)/share/doc/rust
cp -R "$docs/COPYRIGHT-library.html" "$docs/licenses" "$out/rust/"
cp Cargo.toml "$out/RKS-Cargo.toml"
