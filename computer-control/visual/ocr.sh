#!/usr/bin/env bash
# ocr.sh PICTURE: read the text in one picture, with no network and no view of home beyond the picture, this folder and
# the Python environment that holds the OCR engine.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
picture="$(realpath -e "${1:?picture}")"
venv="$(realpath -e "${DOCKET_OCR_VENV:-$here/../../agent/python/.venv}")"
args=(--unshare-user --unshare-net --unshare-pid --unshare-uts --unshare-ipc --die-with-parent --new-session --ro-bind / / --dev /dev --proc /proc)
for d in /home /root /run /tmp /var/tmp /media /mnt /srv; do [ -d "$d" ] && args+=(--tmpfs "$d"); done
args+=(--ro-bind "$venv" "$venv" --ro-bind "$here" "$here" --ro-bind "$picture" "$picture"
       --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv OMP_NUM_THREADS 4 --setenv MKL_NUM_THREADS 4)
exec bwrap "${args[@]}" "$venv/bin/python" -I "$here/ocr.py" "$picture"
