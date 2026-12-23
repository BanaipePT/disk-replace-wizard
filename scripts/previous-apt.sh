#!/usr/bin/env bash
# Only retain packages previously published to this APT channel.
set -euo pipefail
cd "$(dirname "$0")/.."
file=disk-replace-wizard_0.6.0-beta_all.deb
digest=1f793d2445f19df315f092838bb41f8910121a0c71b58d0f37e99cc64a55827a
case ${1:-} in
    --fetch)
        mkdir -p previous
        curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
          "https://github.com/BanaipePT/disk-replace-wizard/releases/download/v0.6.0-beta/$file" -o "previous/$file"
        ;;
    --check) ;;
    *) exit 2 ;;
esac
printf '%s  %s\n' "$digest" "previous/$file" | sha256sum -c -
