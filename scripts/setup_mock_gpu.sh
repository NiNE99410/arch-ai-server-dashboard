#!/usr/bin/env bash
# Install a fake /usr/local/bin/nvidia-smi for VM / GPU-less testing.
#
#   sudo bash scripts/setup_mock_gpu.sh            # install fake nvidia-smi
#   sudo bash scripts/setup_mock_gpu.sh --remove   # remove it
#
# The fake reports an RTX 3060 12 GiB and understands the flags this dashboard
# (and most tools) use:
#   nvidia-smi
#   nvidia-smi -L | --list-gpus
#   nvidia-smi --query-gpu=index,name,memory.used,memory.total,... --format=csv,noheader[,nounits]
#   nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv
#
# Environment:
#   MOCK_GPU_NAME="NVIDIA GeForce RTX 3060"
#   MOCK_GPU_MEMORY_MIB=12288
#   MOCK_GPU_MEM_USED_MIB=1024
set -euo pipefail

TARGET="${MOCK_NVIDIA_SMI_PATH:-/usr/local/bin/nvidia-smi}"
if [ "${1:-}" = "--remove" ]; then
  rm -f "$TARGET"
  echo "removed $TARGET"
  exit 0
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "run with sudo: sudo bash $0" >&2
  exit 1
fi

cat > "$TARGET" <<'MOCK'
#!/usr/bin/env bash
# Fake nvidia-smi (mock GPU for VM testing) — installed by scripts/setup_mock_gpu.sh
NAME="${MOCK_GPU_NAME:-NVIDIA GeForce RTX 3060}"
TOTAL="${MOCK_GPU_MEMORY_MIB:-12288}"
USED="${MOCK_GPU_MEM_USED_MIB:-1024}"
FREE=$(( TOTAL - USED ))
UTIL="${MOCK_GPU_UTIL:-7}"
TEMP="${MOCK_GPU_TEMP:-41}"
POWER="${MOCK_GPU_POWER:-23.4}"
POWER_LIMIT="${MOCK_GPU_POWER_LIMIT:-170.0}"
FAN="${MOCK_GPU_FAN:-0}"
DRIVER="${MOCK_GPU_DRIVER:-570.86.16}"
CUDA="${MOCK_GPU_CUDA:-12.8}"
UUID="GPU-00000000-0000-0000-0000-00000000mock"
BUS="00000000:01:00.0"
SERIAL="MOCK0000000001"

field_value() {
  case "$1" in
    index) printf '0' ;;
    name) printf '%s' "$NAME" ;;
    uuid) printf '%s' "$UUID" ;;
    serial) printf '%s' "$SERIAL" ;;
    pci.bus_id|pci.bus) printf '%s' "$BUS" ;;
    driver_version) printf '%s' "$DRIVER" ;;
    display_mode) printf 'Disabled' ;;
    persistence_mode) printf 'Enabled' ;;
    fan.speed) printf '%s' "$FAN" ;;
    utilization.gpu) printf '%s' "$UTIL" ;;
    utilization.memory) printf '1' ;;
    memory.total) printf '%s' "$TOTAL" ;;
    memory.used) printf '%s' "$USED" ;;
    memory.free) printf '%s' "$FREE" ;;
    temperature.gpu) printf '%s' "$TEMP" ;;
    temperature.memory) printf '%s' "$TEMP" ;;
    power.draw) printf '%s' "$POWER" ;;
    power.limit) printf '%s' "$POWER_LIMIT" ;;
    power.default_limit) printf '%s' "$POWER_LIMIT" ;;
    clocks.sm) printf '210' ;;
    clocks.mem) printf '7001' ;;
    compute_mode) printf 'Default' ;;
    mig.mode.current) printf 'N/A' ;;
    *) printf 'N/A' ;;
  esac
}

print_table() {
  cat <<EOF
Tue Dec 16 12:00:00 2026
+-----------------------------------------------------------------------------------------+
| NVIDIA-SMI $DRIVER              Driver Version: $DRIVER      CUDA Version: $CUDA     |
|-----------------------------------------+------------------------+----------------------+
| GPU  Name                 Persistence-M | Bus-Id          Disp.A | Volatile Uncorr. ECC |
| Fan  Temp   Perf          Pwr:Usage/Cap |           Memory-Usage | GPU-Util  Compute M. |
|                                         |                        |               MIG M. |
|=========================================+========================+======================|
|   0  $NAME             On  |   $BUS  Off  |                  N/A |
|  0%   ${TEMP}C    P8             ${POWER}W / ${POWER_LIMIT}W |  ${USED}MiB / ${TOTAL}MiB |     ${UTIL}%      Default |
|                                         |                        |                  N/A |
+-----------------------------------------+------------------------+----------------------+
| Processes:                                                                              |
|  GPU   GI   CI        PID   Type   Process name                              GPU Memory |
|        ID   ID                                                               Usage      |
|=========================================================================================|
|    0   N/A  N/A       N/A      G   /usr/lib/Xorg                                   N/A |
+-----------------------------------------------------------------------------------------+
EOF
}

query=""
fmt="table"
format_seen=0
args=("$@")
i=0
while [ $i -lt ${#args[@]} ]; do
  a="${args[$i]}"
  case "$a" in
    --query-gpu=*) query="${a#--query-gpu=}" ;;
    --query-gpu)   i=$((i+1)); query="${args[$i]:-}" ;;
    --query-compute-apps=*)
      # no compute processes on the mock card
      exit 0 ;;
    --format=*)
      fmt="${a#--format=}"; format_seen=1
      # csv,noheader,nounits -> csv
      [ "${fmt%%%,*}" = "csv" ] && fmt="csv" ;;
    -L|--list-gpus)
      printf 'GPU 0: %s (UUID: %s)\n' "$NAME" "$UUID"; exit 0 ;;
    -q|--query|--help|-h)
      print_table; exit 0 ;;
  esac
  i=$((i+1))
done

if [ -n "$query" ]; then
  out=""
  IFS=',' read -r -a fields <<< "$query"
  for f in "${fields[@]}"; do
    f="$(printf '%s' "$f" | tr -d ' ')"
    val="$(field_value "$f")"
    # The real tool appends " MiB" / " W" / " %" unless nounits is requested.
    if [ "$format_seen" = "1" ] && [[ ",$fmt," != *",nounits,"* ]]; then
      case "$f" in
        memory.*) val="$val MiB" ;;
        power.*) val="$val W" ;;
        fan.speed|utilization.*) val="$val %" ;;
        temperature.*) val="$val C" ;;
      esac
    fi
    if [ -z "$out" ]; then out="$val"; else out="$out, $val"; fi
  done
  printf '%s\n' "$out"
  exit 0
fi

print_table
MOCK

chmod 755 "$TARGET"
echo "installed $TARGET (mock: $("$TARGET" --query-gpu=name,memory.total,driver_version --format=csv,noheader))"
echo "dashboard gpu_info() check:"
"$TARGET" --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed --format=csv,noheader,nounits
