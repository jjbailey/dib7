#!/bin/bash
# bin/cleanup-dib-build.sh
# vim: set tabstop=4 shiftwidth=4 expandtab:

set -euo pipefail

dry_run=0
case "${1:-}" in
    "") ;;
    --dry-run) dry_run=1 ;;
    -h|--help)
        echo 'Usage: cleanup-dib-build.sh [--dry-run]'
        echo 'Requires DIB_BUILD_DIR; accepts DIB_TMP_DIR and DIB_VG_NAME.'
        exit 0
        ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
esac

build_dir="$(realpath -m -- "${DIB_BUILD_DIR:?DIB_BUILD_DIR is required}")"
dib_tmp="$(realpath -m -- "${DIB_TMP_DIR:-${TMPDIR:-/tmp}/dib_}")"
dib_tmp_root="${dib_tmp%/dib_}"
if [ "$dib_tmp_root" = "$dib_tmp" ] ; then
    dib_tmp_root="$(dirname -- "$dib_tmp")"
fi
vg_name="${DIB_VG_NAME:-vg1}"

run()
{
    if ((dry_run)); then
        printf '+ '
        printf '%q ' "$@"
        printf '\n'
    else
        "$@"
    fi
}

run_best_effort()
{
    if ((dry_run)); then
        run "$@"
    else
        "$@" || true
    fi
}

# The bracket expression prevents pgrep from matching this script's command
# line. Refuse to touch shared state while another image build runs.
other_build="$(pgrep -f '(bin|lib)/disk-image[-]create' | tr '\n' ' ' || true)"
if [ -n "$other_build" ]; then
    echo "another image build is already running (pids: $other_build)" >&2
    echo "refusing to tear down shared state underneath it" >&2
    exit 1
fi

mount_points="$(mount | awk -v root="$build_dir" -v tmp="$dib_tmp" '
  { mp = $3 }
  index(mp, root) == 1 && (length(mp) == length(root) || substr(mp, length(root) + 1, 1) == "/") { print length(mp), mp; next }
  index(mp, tmp) == 1 { print length(mp), mp }
' | sort -rn | cut -d" " -f2-)"
while IFS= read -r mount_point; do
    [ -z "$mount_point" ] || run umount -l "$mount_point"
done <<< "$mount_points"

# A loop name can belong to another workload. Resolve ownership from its backing
# file before touching LVM, and keep members of any volume group we leave intact.
declare -A owned_loops=() protected_loops=()

# Inventory probes are best-effort. A failed or partial listing only makes the
# ownership checks below more conservative: an unlisted loop is never treated
# as owned, and an unlisted or "[unknown]" PV keeps its volume group intact.
probe()
{
    local output
    if ! output="$("$@" 2>/dev/null)"; then
        echo "warning: '$*' failed; using whatever it listed" >&2
    fi
    printf '%s\n' "$output"
}

loop_devices="$(probe losetup -l --noheadings -O NAME,BACK-FILE)"
while read -r dev back; do
    [[ $dev =~ ^/dev/loop[0-9]+$ && $back == /* ]] || continue
    back="${back% (deleted)}"
    case "$back" in
        "$build_dir"/*|"$dib_tmp"*) owned_loops["$dev"]=1 ;;
    esac
done <<< "$loop_devices"

if ((${#owned_loops[@]})) || vgs "$vg_name" >/dev/null 2>&1; then
    pv_inventory="$(probe pvs --noheadings --separator '|' -o pv_name,vg_name)"
    candidate_pvs=() candidate_loops=()
    candidate_owned=1
    while IFS='|' read -r pv vg; do
        pv="${pv//[[:space:]]/}"
        vg="${vg//[[:space:]]/}"
        [ -n "$vg" ] || continue
        if [[ $pv =~ ^/dev/(mapper/)?(loop[0-9]+)(p[0-9]+)?$ ]]; then
            loop_dev="/dev/${BASH_REMATCH[2]}"
        else
            loop_dev=""
        fi
        if [ "$vg" = "$vg_name" ]; then
            candidate_pvs+=("$pv")
            if [[ -n $loop_dev && ${owned_loops[$loop_dev]:-} ]]; then
                candidate_loops+=("$loop_dev")
            else
                candidate_owned=0
            fi
        elif [[ -n $loop_dev && ${owned_loops[$loop_dev]:-} ]]; then
            protected_loops["$loop_dev"]=1
        fi
    done <<< "$pv_inventory"

    if ((${#candidate_pvs[@]})); then
        if ((candidate_owned)) && run vgchange -an "$vg_name" && run vgremove -f "$vg_name"; then
            for pv in "${candidate_pvs[@]}"; do
                run_best_effort pvremove -ff -y "$pv"
            done
        else
            for loop_dev in "${candidate_loops[@]}"; do
                protected_loops["$loop_dev"]=1
            done
            if ! ((candidate_owned)); then
                # Not provably ours (for example, a build that used another
                # TMP_DIR), so leave it. Say so: an LVM build fails while it exists.
                printf "warning: leaving volume group '%s' (PVs: %s): not every PV is a loop backed by %s or %s*\n" \
                    "$vg_name" "${candidate_pvs[*]}" "$build_dir" "$dib_tmp" >&2
                printf "warning: an LVM image build will fail until '%s' is removed by hand\n" "$vg_name" >&2
            fi
        fi
    fi
fi

if ((${#protected_loops[@]})); then
    printf 'DIB loop devices still belong to a volume group left intact: %s\n' "${!protected_loops[*]}" >&2
    exit 1
fi

for loop_dev in "${!owned_loops[@]}"; do
    loop_name="${loop_dev##*/}"
    for dm_name in $(dmsetup ls 2>/dev/null | awk -v prefix="${loop_name}p" '$1 ~ "^" prefix "[0-9]+$" { print $1 }' || true); do
        run_best_effort dmsetup remove "$dm_name"
    done
    run_best_effort losetup -d "$loop_dev"
done

run_best_effort find "$dib_tmp_root" -maxdepth 1 -type d \
    \( -name 'dib_build.*' -o -name 'dib_image.*' \) -exec rm -rf {} +
if [ -d "$build_dir" ]; then
    run_best_effort find "$build_dir" -maxdepth 1 -type d \
        -name '.dib-image-cache.*' -exec rm -rf {} +
fi
