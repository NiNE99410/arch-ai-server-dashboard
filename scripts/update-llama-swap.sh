#!/usr/bin/env bash
# Update the llama-swap binary from GitHub releases, keep the staged repo
# binary in sync when present, and restart + health-check the service.
#
# Called by the dashboard's component updater:
#   sudo -n env COMPONENTS_ONLY=1 UPDATE_LLAMA_SWAP=1 bash scripts/update-llama-swap.sh
# Supports DRY_RUN=1 (prints the plan without touching the machine).
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_pacman_unlocked

UPDATE_LLAMA_SWAP="${UPDATE_LLAMA_SWAP:-1}"
LLAMA_SWAP_REPO="${LLAMA_SWAP_REPO:-mostlygeek/llama-swap}"
LLAMA_SWAP_RELEASE_API="${LLAMA_SWAP_RELEASE_API:-https://api.github.com/repos/${LLAMA_SWAP_REPO}/releases/latest}"
LLAMA_SWAP_DEST="${LLAMA_SWAP_DEST:-/usr/local/bin/llama-swap}"
LLAMA_SWAP_STAGED="${LLAMA_SWAP_STAGED:-${LLAMA_SWAP_BIN:-${INSTALL_DIR}/bin/llama-swap}}"
LLAMA_SWAP_CONFIG="${LLAMA_SWAP_CONFIG:-/etc/llama-swap/config.yaml}"
LLAMA_SWAP_HEALTH_URL="${LLAMA_SWAP_URL:-http://127.0.0.1:1234}"
LLAMA_SWAP_HEALTH_URL="${LLAMA_SWAP_HEALTH_URL%/}"
STAGED_NOTE=""

if [ "$UPDATE_LLAMA_SWAP" != "1" ]; then
  info "llama-swap update not requested (UPDATE_LLAMA_SWAP=$UPDATE_LLAMA_SWAP)"
  exit 0
fi

require_root

case "$(uname -m)" in
  x86_64|amd64) ARCH="amd64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) die "unsupported architecture for llama-swap release: $(uname -m)" ;;
esac

section "llama-swap update (linux_${ARCH})"
if [ -x "$LLAMA_SWAP_DEST" ]; then
  OLD_VERSION="$("$LLAMA_SWAP_DEST" -version 2>/dev/null | head -1 || true)"
  info "current : ${OLD_VERSION:-unknown} (${LLAMA_SWAP_DEST})"
elif [ -x "$LLAMA_SWAP_STAGED" ]; then
  OLD_VERSION="$("$LLAMA_SWAP_STAGED" -version 2>/dev/null | head -1 || true)"
  info "current : ${OLD_VERSION:-unknown} (${LLAMA_SWAP_STAGED}; system binary missing)"
elif have llama-swap; then
  LLAMA_SWAP_DEST="$(command -v llama-swap)"
  OLD_VERSION="$("$LLAMA_SWAP_DEST" -version 2>/dev/null | head -1 || true)"
  info "current : ${OLD_VERSION:-unknown} (${LLAMA_SWAP_DEST})"
elif is_dry; then
  info "current : not installed (${LLAMA_SWAP_DEST})"
else
  die "ไม่พบ llama-swap ที่ติดตั้งอยู่ (${LLAMA_SWAP_DEST}) — รัน ./install.sh ก่อน"
fi

if [ -e "$LLAMA_SWAP_STAGED" ]; then
  STAGED_NOTE=" (+ staged ${LLAMA_SWAP_STAGED})"
fi

if is_dry; then
  info "[dry-run] would fetch ${LLAMA_SWAP_RELEASE_API} for linux_${ARCH}"
  info "[dry-run] would verify the release checksum and test the new binary"
  info "[dry-run] would back up ${LLAMA_SWAP_DEST} -> ${LLAMA_SWAP_DEST}.bak"
  info "[dry-run] would atomically install ${LLAMA_SWAP_DEST}${STAGED_NOTE}"
  info "[dry-run] would restart llama-swap.service and roll back if health checks fail"
  ok "llama-swap update dry-run complete"
  exit 0
fi

have curl || die "curl is required to download llama-swap releases"
have python3 || die "python3 is required to resolve the latest llama-swap release"
have tar || die "tar is required to unpack the llama-swap archive"

WORK="$(mktemp -d /tmp/llama-swap-update.XXXXXX)"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

if ! curl -fsSL --connect-timeout 15 --max-time 60 \
    "$LLAMA_SWAP_RELEASE_API" -o "$WORK/release.json"; then
  die "ไม่สามารถดึงข้อมูล release ล่าสุดของ llama-swap ได้: ${LLAMA_SWAP_RELEASE_API}"
fi

SELECTION="$(
  python3 - "$WORK/release.json" "$ARCH" <<'PY'
import json
import re
import sys

path, arch = sys.argv[1], sys.argv[2]
try:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
except Exception as e:
    print(f"invalid release json: {e}", file=sys.stderr)
    sys.exit(1)
if not isinstance(data, dict):
    print("unexpected release payload", file=sys.stderr)
    sys.exit(1)

tag = str(data.get("tag_name") or data.get("name") or "").strip()
assets = data.get("assets") if isinstance(data.get("assets"), list) else []
alias = r"(?:amd64|x86_64)" if arch == "amd64" else r"(?:arm64|aarch64)"
asset_name = asset_url = ""
sums_url = ""
for asset in assets:
    if not isinstance(asset, dict):
        continue
    name = str(asset.get("name") or "")
    url = str(asset.get("browser_download_url") or "")
    if not name or not url:
        continue
    if not sums_url and re.search(r"checksum|sha256", name, re.I) and name.endswith(".txt"):
        sums_url = url
    if not asset_name and re.search(r"linux", name, re.I) \
       and re.search(alias, name, re.I) \
       and re.search(r"\.(?:tar\.gz|tgz)$", name, re.I):
        asset_name = name
        asset_url = url
if not asset_url:
    print(f"no linux {arch} archive in release {tag or '?'}", file=sys.stderr)
    sys.exit(1)
print("\t".join([tag, asset_name, asset_url, sums_url]))
PY
)" || die "ไม่พบไฟล์ release ของ llama-swap สำหรับ linux_${ARCH}"

IFS=$'\t' read -r TAG ASSET_NAME ASSET_URL SUMS_URL <<< "$SELECTION"
TAG="${TAG:-unknown}"
info "release : ${TAG} · ${ASSET_NAME}"

if ! curl -fsSL --connect-timeout 15 --max-time 300 "$ASSET_URL" -o "$WORK/$ASSET_NAME"; then
  die "ดาวน์โหลด llama-swap release ไม่สำเร็จ: ${ASSET_URL}"
fi

if [ -n "$SUMS_URL" ]; then
  if curl -fsSL --connect-timeout 15 --max-time 60 "$SUMS_URL" -o "$WORK/checksums.txt"; then
    EXPECTED="$(awk -v f="$ASSET_NAME" '$2 == f || $2 == "*" f { print $1; exit }' "$WORK/checksums.txt" || true)"
    if [ -n "$EXPECTED" ] && have sha256sum; then
      ACTUAL="$(sha256sum "$WORK/$ASSET_NAME" | awk '{print $1}')"
      if [ "$ACTUAL" != "$EXPECTED" ]; then
        die "checksum ไม่ตรงกันสำหรับ ${ASSET_NAME} — ยกเลิกการอัปเดต"
      fi
      ok "checksum verified (sha256)"
    else
      warn "ไม่พบ checksum ของ ${ASSET_NAME} — ดำเนินการต่อโดยไม่ตรวจ checksum"
    fi
  else
    warn "ดาวน์โหลด checksums.txt ไม่สำเร็จ — ดำเนินการต่อโดยไม่ตรวจ checksum"
  fi
else
  warn "release ไม่มี checksums — ดำเนินการต่อโดยไม่ตรวจ checksum"
fi

mkdir -p "$WORK/extract"
if ! tar -xzf "$WORK/$ASSET_NAME" -C "$WORK/extract"; then
  die "แตกไฟล์ ${ASSET_NAME} ไม่สำเร็จ"
fi
NEW_BIN="$(find "$WORK/extract" -maxdepth 4 -type f -name 'llama-swap' -print -quit 2>/dev/null || true)"
if [ -z "$NEW_BIN" ]; then
  NEW_BIN="$(find "$WORK/extract" -maxdepth 4 -type f -name 'llama-swap*' -perm -u+x -print -quit 2>/dev/null || true)"
fi
[ -n "$NEW_BIN" ] || die "ไม่พบไฟล์ llama-swap ใน archive ${ASSET_NAME}"
chmod 755 "$NEW_BIN"

if ! NEW_VERSION="$("$NEW_BIN" -version 2>&1 | head -1)"; then
  die "binary llama-swap ใหม่รัน -version ไม่ผ่าน — ยกเลิกการอัปเดต"
fi
[ -n "$NEW_VERSION" ] || die "binary llama-swap ใหม่ไม่แสดงเวอร์ชัน — ยกเลิกการอัปเดต"
info "new     : ${NEW_VERSION}"

if [ -r "$LLAMA_SWAP_CONFIG" ]; then
  if ! "$NEW_BIN" -config "$LLAMA_SWAP_CONFIG" -validate >"$WORK/validate.log" 2>&1; then
    tail -n 20 "$WORK/validate.log" >&2 || true
    die "config validation ไม่ผ่านกับ binary ใหม่ — คง binary เดิมไว้"
  fi
  ok "config validation passed"
fi

install_binary_file() {
  local src="$1" dest="$2" owner="$3" group="$4" tmp
  tmp="$(mktemp "$(dirname "$dest")/.llama-swap.XXXXXX")"
  if ! install -m 755 -o "$owner" -g "$group" "$src" "$tmp"; then
    rm -f "$tmp"
    return 1
  fi
  if ! mv -f "$tmp" "$dest"; then
    rm -f "$tmp"
    return 1
  fi
}

service_unit_kind() {
  if have systemctl; then
    if [ -f /etc/systemd/system/llama-swap.service ] || \
       systemctl cat llama-swap.service >/dev/null 2>&1; then
      printf 'system\n'
      return 0
    fi
    if [ -n "$TARGET_USER" ] && id "$TARGET_USER" >/dev/null 2>&1 && have runuser; then
      if runuser -u "$TARGET_USER" -- systemctl --user cat llama-swap-user.service >/dev/null 2>&1; then
        printf 'user\n'
        return 0
      fi
    fi
  fi
  printf 'none\n'
}

restart_llama_swap_service() {
  local mode="$1"
  case "$mode" in
    system)
      systemctl restart llama-swap.service
      ;;
    user)
      runuser -u "$TARGET_USER" -- systemctl --user restart llama-swap-user.service
      ;;
    *)
      return 2
      ;;
  esac
}

wait_for_llama_swap() {
  local tries="${1:-40}" code
  if have curl; then
    local i
    for i in $(seq 1 "$tries"); do
      code="$(curl -sS -o /dev/null -m 2 -w '%{http_code}' "${LLAMA_SWAP_HEALTH_URL}/health" 2>/dev/null || true)"
      if [ -n "$code" ] && [ "$code" != "000" ]; then
        return 0
      fi
      sleep 0.5
    done
    return 1
  fi
  sleep 3
  return 0
}

SERVICE_MODE="$(service_unit_kind)"
HAD_DEST=0
[ -x "$LLAMA_SWAP_DEST" ] && HAD_DEST=1
HAD_STAGED=0
if [ "$LLAMA_SWAP_STAGED" != "$LLAMA_SWAP_DEST" ] && [ -e "$LLAMA_SWAP_STAGED" ]; then
  HAD_STAGED=1
fi

BACKUP="${LLAMA_SWAP_DEST}.bak"
if [ "$HAD_DEST" = "1" ]; then
  cp -p "$LLAMA_SWAP_DEST" "$BACKUP"
  chmod 755 "$BACKUP" 2>/dev/null || true
fi
STAGED_BACKUP=""
if [ "$HAD_STAGED" = "1" ]; then
  STAGED_BACKUP="$WORK/llama-swap.staged.bak"
  cp -pL "$LLAMA_SWAP_STAGED" "$STAGED_BACKUP"
fi

rollback_llama_swap() {
  warn "rollback: คืนค่า llama-swap binary เดิม"
  if [ "$HAD_DEST" = "1" ]; then
    [ -f "$BACKUP" ] && install_binary_file "$BACKUP" "$LLAMA_SWAP_DEST" root root || true
  else
    rm -f "$LLAMA_SWAP_DEST" || true
  fi
  if [ "$HAD_STAGED" = "1" ] && [ -f "$STAGED_BACKUP" ]; then
    install_binary_file "$STAGED_BACKUP" "$LLAMA_SWAP_STAGED" "$TARGET_USER" "$TARGET_GROUP" || true
  fi
  if [ "$SERVICE_MODE" != "none" ]; then
    restart_llama_swap_service "$SERVICE_MODE" >/dev/null 2>&1 || true
  fi
}

if ! install_binary_file "$NEW_BIN" "$LLAMA_SWAP_DEST" root root; then
  die "ติดตั้ง llama-swap binary ใหม่ไม่สำเร็จ"
fi
ok "installed ${LLAMA_SWAP_DEST}"

if [ "$HAD_STAGED" = "1" ]; then
  if ! install_binary_file "$NEW_BIN" "$LLAMA_SWAP_STAGED" "$TARGET_USER" "$TARGET_GROUP"; then
    rollback_llama_swap
    die "อัปเดต staged binary ใน repo ไม่สำเร็จ — rollback แล้ว"
  fi
  ok "staged repo binary updated: ${LLAMA_SWAP_STAGED}"
fi

if [ "$SERVICE_MODE" != "none" ]; then
  if ! restart_llama_swap_service "$SERVICE_MODE"; then
    rollback_llama_swap
    die "restart llama-swap.service ไม่สำเร็จ — rollback binary เดิมแล้ว"
  fi
  if ! wait_for_llama_swap 40; then
    rollback_llama_swap
    die "llama-swap เวอร์ชันใหม่ไม่ตอบสนองหลัง restart — rollback binary เดิมแล้ว"
  fi
  ok "llama-swap service restarted and healthy (${LLAMA_SWAP_HEALTH_URL})"
else
  warn "ไม่พบ systemd unit ของ llama-swap — อัปเดต binary แล้วแต่ไม่ได้ restart บริการ"
fi

ok "llama-swap updated to ${TAG}: ${LLAMA_SWAP_DEST}"
info "previous binary backup: ${BACKUP}"
info "version: $("$LLAMA_SWAP_DEST" -version 2>/dev/null | head -1 || true)"
