#!/usr/bin/env bash
# Retain only packages already published to this APT channel.
set -euo pipefail
cd "$(dirname "$0")/.."
for version in 0.6.0 0.7.0 0.8.0 0.9.0 1.0.0; do
    file=disk-replace-wizard_${version}-beta_all.deb
    case $version in
        0.6.0) digest=1f793d2445f19df315f092838bb41f8910121a0c71b58d0f37e99cc64a55827a ;;
        0.7.0) digest=0d6f8e81a3c913bac05e588db23c0628a1ca65ed131cc06c2eae1089d8434903 ;;
        0.8.0) digest=2ab1e67d3e07120b5e5afeba3eaa51b4b5e6937746b8032c0ab6603cabe752b5 ;;
        1.0.0) digest=a8887ce8f7fea83b0190bb9bc25c62f4a68dbb00c6bcfd3d7a1ffa6e0690d708 ;;
        0.9.0) digest=2e472301dfdf7049e0ab872db23032280fb13176db4ce50193075dd060d3933d ;;
    esac
    case ${1:-} in
        --fetch)
            mkdir -p previous
            curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
              "https://github.com/BanaipePT/disk-replace-wizard/releases/download/v$version-beta/$file" -o "previous/$file"
            ;;
        --check) ;;
        *) exit 2 ;;
    esac
    printf '%s  %s\n' "$digest" "previous/$file" | sha256sum -c -
done
