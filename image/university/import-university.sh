#!/usr/bin/env bash
# ARCA university pack: first-boot Kolibri import (university pack, Task 4).
#
# Runs as root from arca-university-import.service (a oneshot ordered
# before kolibri.service). Everything it needs was pushed by
# provision-vm.sh and installed by install-university.sh:
#
#   /opt/compendium/university/kolibri-0.19.5.pex   (pinned runtime)
#   /opt/compendium/university/channels/*.sqlite3   (license-filtered channel dbs)
#   /opt/compendium/university/import-manifest.tsv  (media hardlink map)
#   /opt/compendium/university/media/<tree>/...     (khan lanes' staged media)
#
# What it does, in order:
#   1. hardlinks every needed media file into Kolibri's content storage
#      ($KOLIBRI_HOME/content/storage/<c1>/<c2>/<checksum>.<ext>), falling
#      back to a logged copy when the link crosses filesystems (EXDEV —
#      Review Focus 5);
#   2. imports each channel db non-interactively;
#   3. creates the ARCA facility, the arca-admin superuser (generated
#      password -> root-only /etc/arca/university-admin, never logged —
#      Review Focus 4), and enables learner self-signup;
#   4. touches /var/lib/kolibri/.arca-import-done ONLY on full success.
#
# Idempotent (Review Focus 3): a re-run with the marker present AND the
# channels verified in Kolibri's content db is a no-op; a missing marker
# (power cut mid-import) re-runs the whole import — the storage links,
# the channel imports, and the facility provisioning are all idempotent.

set -euo pipefail

UNIVERSITY_DIR="/opt/compendium/university"
KOLIBRI_USER="kolibri"
KOLIBRI_HOME="/var/lib/kolibri"
PEX="${UNIVERSITY_DIR}/kolibri-0.19.5.pex"
CHANNELS_DIR="${UNIVERSITY_DIR}/channels"
IMPORT_MANIFEST="${UNIVERSITY_DIR}/import-manifest.tsv"
STORAGE_DIR="${KOLIBRI_HOME}/content/storage"
MARKER="${KOLIBRI_HOME}/.arca-import-done"
ADMIN_CRED="/etc/arca/university-admin"
ADMIN_USER="arca-admin"

log() {
    echo "[import-university] $*"
}

die() {
    echo "[import-university] ERROR: $*" >&2
    exit 1
}

kolibri_cmd() {
    # Every kolibri command runs as the service user so all files under
    # KOLIBRI_HOME stay kolibri-owned; HOME is pinned because the pex
    # extracts itself under $HOME/.pex on first run.
    runuser -u "${KOLIBRI_USER}" -- env \
        HOME="${KOLIBRI_HOME}" KOLIBRI_HOME="${KOLIBRI_HOME}" \
        python3 "${PEX}" "$@"
}

channels_present() {
    # Cheap verification for the re-run guard: every pushed channel db
    # must be registered in Kolibri's content database.
    local expected="" db
    for db in "${CHANNELS_DIR}"/*.sqlite3; do
        expected+=" $(basename "${db}" .sqlite3)"
    done
    kolibri_cmd manage shell -c "
import sys
from kolibri.core.content.models import ChannelMetadata
present = {str(value).replace('-', '') for value in ChannelMetadata.objects.values_list('id', flat=True)}
expected = set('${expected}'.split())
sys.exit(0 if expected <= present else 1)
" >/dev/null 2>&1
}

stage_media() {
    [[ -f "${IMPORT_MANIFEST}" ]] || die "import manifest missing: ${IMPORT_MANIFEST}"
    local src dst target linked=0 copied=0 present=0
    while IFS=$'\t' read -r src dst; do
        [[ -n "${src}" && "${src}" != \#* ]] || continue
        target="${STORAGE_DIR}/${dst}"
        if [[ -e "${target}" ]]; then
            present=$((present + 1))
            continue
        fi
        mkdir -p "$(dirname "${target}")"
        if ln "${UNIVERSITY_DIR}/${src}" "${target}" 2>/dev/null; then
            linked=$((linked + 1))
        else
            # Review Focus 5: the university dir and KOLIBRI_HOME may sit
            # on different filesystems (EXDEV) — fall back to a copy,
            # logged, never a failed import.
            log "hardlink failed for ${src} (cross-device?) — copying instead"
            cp --reflink=auto "${UNIVERSITY_DIR}/${src}" "${target}"
            copied=$((copied + 1))
        fi
    done <"${IMPORT_MANIFEST}"
    log "media staged into ${STORAGE_DIR}: ${linked} hardlinked, ${copied} copied, ${present} already present"
}

import_channels() {
    local db channel_id drive_db
    for db in "${CHANNELS_DIR}"/*.sqlite3; do
        channel_id="$(basename "${db}" .sqlite3)"
        # A local import reads the channel db from the drive's
        # content/databases/; the drive IS KOLIBRI_HOME here, whose
        # content/storage/ stage_media already populated.
        drive_db="${KOLIBRI_HOME}/content/databases/${channel_id}.sqlite3"
        mkdir -p "$(dirname "${drive_db}")"
        if [[ ! -e "${drive_db}" ]]; then
            ln "${db}" "${drive_db}" 2>/dev/null ||
                cp --reflink=auto "${db}" "${drive_db}"
        fi
        chown "${KOLIBRI_USER}:${KOLIBRI_USER}" "${drive_db}"
        log "importing channel ${channel_id}"
        # PINNED 0.19.5 import invocation — ONE line, verified/corrected
        # by T6 against the pex's own --help output in the live VM.
        kolibri_cmd manage importcontent "${channel_id}" --local --drive "${KOLIBRI_HOME}"
    done
}

provision_facility() {
    if [[ -f "${ADMIN_CRED}" ]]; then
        log "admin credential already provisioned (${ADMIN_CRED}); skipping"
        return
    fi
    # Review Focus 4 (binding): the generated password goes ONLY into the
    # root-only credential file and the provisioning command's
    # environment — never echoed, never logged, never in the unit's
    # StandardOutput.
    local password
    password="$(openssl rand -base64 24)"
    install -m 0600 -o root -g root /dev/null "${ADMIN_CRED}"
    {
        printf 'ARCA university (Kolibri) administrator\n'
        printf 'username: %s\n' "${ADMIN_USER}"
        printf 'password: %s\n' "${password}"
    } >> "${ADMIN_CRED}"
    # Non-interactive facility + superuser + learner self-signup via a
    # `manage shell -c` snippet (0.19.5 has no non-interactive
    # createsuperuser for facility users; the interactive operator
    # fallback is `kolibri manage createsuperuser`). T6 verifies this
    # snippet live.
    ARCA_ADMIN_PASSWORD="${password}" ARCA_ADMIN_USER="${ADMIN_USER}" \
        kolibri_cmd manage shell -c "
import os
from kolibri.core.auth.models import Facility, FacilityDataset, FacilityUser, Role
facility, _ = Facility.objects.get_or_create(name='ARCA')
dataset, _ = FacilityDataset.objects.get_or_create(facility=facility)
dataset.learner_can_sign_up = True
dataset.save()
user = FacilityUser.objects.filter(username=os.environ['ARCA_ADMIN_USER'], facility=facility).first()
if user is None:
    user = FacilityUser(username=os.environ['ARCA_ADMIN_USER'], facility=facility)
user.set_password(os.environ['ARCA_ADMIN_PASSWORD'])
user.is_active = True
user.save()
if not user.roles.filter(role_name='superuser').exists():
    Role.objects.create(user=user, collection=facility, role_name='superuser')
"
    unset password
    log "facility 'ARCA' + superuser '${ADMIN_USER}' provisioned (credential: ${ADMIN_CRED}, root-only 0600)"
}

main() {
    [[ "${EUID}" -eq 0 ]] || die "must run as root (arca-university-import.service)"
    [[ -f "${PEX}" ]] || die "Kolibri runtime missing: ${PEX}"
    compgen -G "${CHANNELS_DIR}/*.sqlite3" >/dev/null ||
        die "no channel databases in ${CHANNELS_DIR}"

    # Idempotency guard (Review Focus 3): a completed import whose
    # channels verify present is a no-op. A missing marker (partial
    # failure: power cut mid-import) re-runs the whole import.
    if [[ -f "${MARKER}" ]] && channels_present; then
        log "import already complete (marker + channels verified) — nothing to do"
        exit 0
    fi

    stage_media
    # Hardlinked/copied storage and its parent dirs must belong to the
    # service user before kolibri writes there.
    chown -R "${KOLIBRI_USER}:${KOLIBRI_USER}" "${KOLIBRI_HOME}"
    import_channels
    provision_facility

    # The marker is earned LAST, only by a fully successful import.
    install -m 0644 -o "${KOLIBRI_USER}" -g "${KOLIBRI_USER}" /dev/null "${MARKER}"
    log "university import complete"
}

main "$@"
