#!/usr/bin/env bash

set -euo pipefail

rg_version=15.1.0
rg_package="ripgrep-${rg_version}-x86_64-unknown-linux-musl"
rg_sha256=1c9297be4a084eea7ecaedf93eb03d058d6faae29bbc57ecdaf5063921491599
rg_install_dir="${RUNNER_TEMP}/box-agent-ripgrep"
rg_download_dir="$(mktemp -d)"
trap 'rm -rf "$rg_download_dir"' EXIT

curl --fail --location --silent --show-error \
  "https://github.com/BurntSushi/ripgrep/releases/download/${rg_version}/${rg_package}.tar.gz" \
  --output "${rg_download_dir}/${rg_package}.tar.gz"
printf '%s  %s\n' "$rg_sha256" "${rg_download_dir}/${rg_package}.tar.gz" | sha256sum --check
tar -xzf "${rg_download_dir}/${rg_package}.tar.gz" -C "$rg_download_dir" "${rg_package}/rg"
install -Dm755 "${rg_download_dir}/${rg_package}/rg" "${rg_install_dir}/rg"
"${rg_install_dir}/rg" --version
printf '%s\n' "$rg_install_dir" >> "$GITHUB_PATH"
