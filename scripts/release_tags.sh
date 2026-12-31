#!/usr/bin/env bash
set -euo pipefail
base=$(cat VERSION)
version=$(cat RELEASE)
number='(0|[1-9][0-9]*)'
[[ "$base" =~ ^$number\.$number\.$number$ ]] || exit 1
if [[ "$version" != "$base" ]]; then
  suffix=$(echo "$version" | cut -d- -f2-)
  [[ "$suffix" =~ ^rc\.[1-9][0-9]*$ && "$version" == "$base-$suffix" ]] || exit 1
fi
if [[ "$GITHUB_EVENT_NAME" != workflow_dispatch && "$GITHUB_REF_NAME" != "v$version" ]]; then
  echo "Expected v$version" >&2
  exit 1
fi
echo "$version"
if [[ "$version" == "$base" ]]; then echo latest; fi
