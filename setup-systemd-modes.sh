#!/usr/bin/env bash
# ตั้งค่าระบบ 2 โหมด: AI Server แบบไม่มีจอ (multi-user) + Desktop KDE (graphical)
# รันด้วย: sudo bash ~/local-ai-headless/setup-systemd-modes.sh
# สคริปต์นี้ไม่ลบไฟล์ข้อมูล/โมเดลใดๆ ทั้งสิ้น
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "ต้องรันด้วย root: sudo bash $0" >&2
  exit 1
fi

echo "== 1) ปิด Ollama ไม่ให้รันซ้อนกับ LM Studio (llmster) =="
systemctl disable --now ollama.service || true

echo "== 2) bluetooth / avahi เฉพาะโหมด Desktop (graphical.target) =="
for s in bluetooth.service avahi-daemon.service avahi-daemon.socket; do
  systemctl disable "$s" || true
  install -d "/etc/systemd/system/${s}.d"
  printf '[Install]\nWantedBy=graphical.target\n' > "/etc/systemd/system/${s}.d/desktop-only.conf"
  echo "wrote /etc/systemd/system/${s}.d/desktop-only.conf"
done
systemctl daemon-reload
for s in bluetooth.service avahi-daemon.service avahi-daemon.socket; do
  systemctl enable "$s"
done

echo "== sddm สำหรับ graphical.target =="
systemctl enable sddm.service

echo "== 3) Default boot = multi-user.target (headless) + บริการที่เปิดตลอดทั้ง 2 โหมด =="
systemctl set-default multi-user.target
for s in sshd.service tailscaled.service docker.service smb.service nmb.service; do
  systemctl enable "$s"
done
systemctl daemon-reload

echo "== 4) ตรวจสอบผล =="
echo "default: $(systemctl get-default)"
for s in ollama.service bluetooth.service avahi-daemon.service avahi-daemon.socket \
         sddm.service sshd.service tailscaled.service docker.service smb.service nmb.service; do
  printf "%-26s enabled=%s active=%s\n" "$s" \
    "$(systemctl is-enabled "$s" 2>/dev/null || echo -)" \
    "$(systemctl is-active "$s" 2>/dev/null || echo -)"
done
echo "graphical.wants (desktop-only):"
ls /etc/systemd/system/graphical.target.wants/ 2>/dev/null | grep -E "bluetooth|avahi|sddm" || true
echo "DONE — ไม่มีการลบไฟล์ใดๆ"
echo "บูตใหม่ด้วย: sudo systemctl reboot  (จะเข้าหัวขาดจอ multi-user)"
echo "เข้าโหมด Desktop ชั่วคราวโดยไม่เปลี่ยนค่าเริ่มต้น: sudo systemctl isolate graphical.target"
