# Arch AI Server Dashboard — Headless Local AI

แดชบอร์ดควบคุมเครื่อง AI แบบ **headless** (ไม่ต้องต่อจอ) บน Arch Linux:

- **llama-swap + CUDA llama.cpp** เป็น backend หลัก (OpenAI-compatible, พอร์ต 1234)
- **Dashboard** (Python ล้วน ไม่มี dependency) สำหรับจัดการโมเดล, แชท, telemetry, API key/usage, รูปภาพ (ComfyUI), log, terminal
- **Open WebUI** (Docker) สำหรับแชททั่วไป ต่อ llama-swap ตัวเดียวกัน
- ระบบล็อกอิน **admin คนเดียว + TOTP 2FA + recovery codes** ตั้งแต่ติดตั้งครั้งแรก
- **ตัวติดตั้งคำสั่งเดียว** (`install.sh`) ที่สแกนฮาร์ดแวร์ ติดตั้งไดรเวอร์/แพ็กเกจ แล้วเปิดใช้ได้ทันที

> ⚠️ **ความปลอดภัย — อ่านก่อนติดตั้ง**
> ระบบนี้ออกแบบให้เข้าถึงผ่าน **Tailscale หรือ LAN ที่ไว้ใจได้เท่านั้น**
> **ห้าม port-forward** พอร์ต `1234`, `3000`, `3001`, `11434`, `8188` ออกจาก router สู่อินเทอร์เน็ตสาธารณะ
> llama-swap พอร์ต 1234 **ไม่มี authentication** (ใช้ภายในเครื่อง/วง LAN เท่านั้น)

---

## สารบัญ

1. [ภาพรวมสถาปัตยกรรม](#1-ภาพรวมสถาปัตยกรรม)
2. [ติดตั้งเครื่องใหม่ด้วยคำสั่งเดียว](#2-ติดตั้งเครื่องใหม่ด้วยคำสั่งเดียว)
3. [ติดตั้งจาก private repo](#3-ติดตั้งจาก-private-repo)
4. [First run: สร้าง admin + 2FA](#4-first-run-สร้าง-admin--2fa)
5. [ตั้งค่า `.env`](#5-ตั้งค่า-env)
6. [โครงสร้างตัวติดตั้ง (5 stage)](#6-โครงสร้างตัวติดตั้ง-5-stage)
7. [ทดสอบบน VM / เครื่องไม่มี GPU](#7-ทดสอบบน-vm--เครื่องไม่มี-gpu)
8. [รีเซ็ตรหัสผ่าน / ล้าง 2FA](#8-รีเซ็ตรหัสผ่าน--ล้าง-2fa)
9. [การใช้ Dashboard แต่ละแท็บ](#9-การใช้-dashboard-แต่ละแท็บ)
10. [API: gateway + llama-swap](#10-api-gateway--llama-swap)
11. [Open WebUI](#11-open-webui)
12. [รีสตาร์ท / ดูแลระบบ](#12-รีสตาร์ท--ดูแลระบบ)
13. [แก้ปัญหาเบื้องต้น](#13-แก้ปัญหาเบื้องต้น)
14. [ความปลอดภัยเชิงเทคนิค](#14-ความปลอดภัยเชิงเทคนิค)
15. [ไฟล์และโฟลเดอร์](#15-ไฟล์และโฟลเดอร์)

---

## 1. ภาพรวมสถาปัตยกรรม

```
                    ┌──────────────────────────────┐
  เบราว์เซอร์ ──────►│  Dashboard :3001             │  login + TOTP, จัดการโมเดล,
  (LAN/Tailscale)   │  (user service, python3)      │  usage, terminal, รูปภาพ
                    └───────┬──────────────┬────────┘
                            │              │
                  /v1 proxy │              │ REST
                            ▼              ▼
                    ┌──────────────┐   ┌──────────────┐
                    │ llama-swap   │   │  ComfyUI     │
                    │ :1234        │   │  :8188       │
                    │ (system svc) │   │ (user svc)   │
                    └──────┬───────┘   └──────────────┘
                           │ spawn per request
                           ▼
                    ┌──────────────┐
                    │ llama-server │  (CUDA / ROCm / CPU)
                    │ + GGUF models│
                    └──────────────┘

  Open WebUI :3000 (docker) ──► llama-swap :1234/v1
```

### บริการและพอร์ต

| บริการ | พอร์ต | รันแบบ | หน้าที่ |
|---|---|---|---|
| SSH (`sshd`) | 22 | system service | ดูแลเครื่องระยะไกล |
| Tailscale (`tailscaled`) | — | system service | เครือข่ายส่วนตัว (แนะนำแทน port-forward) |
| Docker | — | system daemon | รัน Open WebUI |
| Open WebUI | 3000 | container `open-webui` (`restart=unless-stopped`) | หน้าแชทสำเร็จรูป |
| **llama-swap** | 1234 | `llama-swap.service` (system) | router โหลด/สลับโมเดลทีละตัว, คืน VRAM |
| **Dashboard** | 3001 | `lmstudio-dashboard.service` (user) | เว็บควบคุมหลัก |
| ComfyUI | 8188 | `comfyui.service` (user, ปกติปิด) | สร้างรูป SDXL/FLUX |
| Ollama (ถ้าเปิด) | 11434 | system service | ไม่ใช่ backend หลักแล้ว |

โมเดล `.gguf` อ่านจาก `~/.lmstudio/models` (และ `~/.lmstudio/hub/models` ถ้ามี) — llama-swap auto-load เมื่อมี request แรก และสลับทีละโมเดลเพื่อคืน VRAM

---

## 2. ติดตั้งเครื่องใหม่ด้วยคำสั่งเดียว

### สิ่งที่ต้องมี

- Arch Linux (base install ที่ boot ด้วย systemd-boot, GRUB หรือ limine)
- ผู้ใช้ปกติที่อยู่ในกลุ่ม `wheel` ( installer จะขอ sudo ครั้งเดียว )
- เน็ตเวิร์กที่ต่อถึง `archlinux.org` และ `github.com`
- ดิสก์ว่างอย่างน้อย ~20 GB (ไม่รวมไฟล์โมเดล)

### ติดตั้ง

```bash
git clone git@github.com:NiNE99410/arch-ai-server-dashboard.git ~/local-ai-headless
cd ~/local-ai-headless
./install.sh
```

ตัวติดตั้งจะ:

1. **ขอ sudo ครั้งเดียว** (`sudo -v` + keepalive เบื้องหลัง)
2. รัน 5 stage ตามลำดับ (ดู [ข้อ 6](#6-โครงสร้างตัวติดตั้ง-5-stage))
3. สร้าง `dashboard/.env` พร้อมสุ่ม `DASHBOARD_SESSION_SECRET` และ `JWT_SECRET` (`openssl rand -hex 32`)
4. เขียน log ทั้งหมดลง `install.log`

### flags ที่ใช้บ่อย

```bash
./install.sh --dry-run            # แสดงทุกคำสั่งที่จะทำ ไม่แก้อะไรเลย
./install.sh --mock-gpu           # VM/no-GPU: nvidia-smi ปลอม (RTX 3060 12 GB)
./install.sh --mock-gpu=AMD       # จำลอง vendor อื่น
./install.sh --cpu                # บังคับ CPU-only
./install.sh --skip-llama-cpp     # ใช้ llama-server ที่มีอยู่ ไม่ build ใหม่
./install.sh --yes                # ไม่ถามยืนยัน
./install.sh --stages=01,02       # รันเฉพาะบาง stage (ทำซ้ำได้)
```

### environment ที่ตัวติดตั้งอ่าน

```bash
MOCK_GPU_TYPE=NVIDIA          # NVIDIA | AMD | INTEL | CPU
TAILSCALE_AUTHKEY=tskey-...   # ถ้าใส่ จะ tailscale up ให้อัตโนมัติ
TAILSCALE_HOSTNAME=ai-box
DASHBOARD_USER=youruser       # user ที่เป็นเจ้าของ stack
DASHBOARD_PORT=3001
INSTALL_DIR=~/local-ai-headless
REPO_URL=git@github.com:NiNE99410/arch-ai-server-dashboard.git
SKIP_LLAMA_CPP=1
```

### หลังติดตั้ง

- เปิด `http://<IP>:3001/setup` สร้าง admin + 2FA (ดูข้อ 4)
- ถ้าเป็นเครื่องที่มีจอ: เครื่องจะบูตเข้า `multi-user.target` (ไม่มี desktop) — เปิด desktop ชั่วคราวได้ด้วย
  `sudo systemctl start graphical.target` และกลับ headless ด้วย `sudo systemctl isolate multi-user.target`
- เปลี่ยนกลับเป็นบูต graphical ถาวร: `sudo systemctl set-default graphical.target`

---

## 3. ติดตั้งจาก private repo

repo นี้ตั้งเป็น **private** — ต้องยืนยันตัวตนก่อนติดตั้ง

### วิธี A — `gh` CLI (แนะนำ)

```bash
# บนเครื่องใหม่ (ติดตั้ง gh ก่อน: sudo pacman -S github-cli)
gh auth login
gh repo clone NiNE99410/arch-ai-server-dashboard ~/local-ai-headless
cd ~/local-ai-headless && ./install.sh
```

### วิธี B — one-liner (ไม่ clone ก่อน)

ใช้ token แนบไปกับ `curl` (สร้าง token ที่ GitHub → Settings → Developer settings → Personal access tokens, สิทธิ์ `repo`):

```bash
read -rsp 'GitHub token: ' GH_TOKEN; echo
GH_TOKEN=$GH_TOKEN bash -c "$(curl -fsSL \
  -H "Authorization: token $GH_TOKEN" \
  https://raw.githubusercontent.com/NiNE99410/arch-ai-server-dashboard/main/install.sh)"
```

ตัวติดตั้งจะ bootstrap repo เองเมื่อไม่พบ `scripts/`:

```bash
REPO_URL=https://<token>@github.com/NiNE99410/arch-ai-server-dashboard.git \
  ./install.sh
```

> อย่าเก็บ token ไว้ใน shell history — ใช้ `read -rs` หรือ `gh auth login` แทน

---

## 4. First run: สร้าง admin + 2FA

เมื่อยังไม่มีบัญชีadmin ระบบจะบังคับเข้าหน้า `/setup` (ทุก path อื่นถูก redirect):

1. เปิด `http://<IP>:3001/setup`
2. ตั้ง **username** (default `admin`) และ **รหัสผ่าน ≥ 10 ตัวอักษร**
3. ระบบสร้าง TOTP secret + **QR Code** (สร้างฝั่ง server ด้วย `qrencode`)
4. สแกนด้วย Google Authenticator / Aegis / 1Password แล้วกรอกรหัส 6 หลัก
5. ระบบแสดง **recovery codes 10 ชุด** (ใช้ได้ครั้งละ 1 ครั้ง) — บันทึกทันที จะไม่แสดงซ้ำ

รายละเอียด:

- บัญชีถูกเก็บที่ `dashboard/state/admin.json` (โหมด `0600`) เป็น **PBKDF2-SHA256 hash 210,000 รอบ** — ไม่มี plaintext บนดิสก์
- TOTP เก็บที่ `dashboard/state/totp.json` (โหมด `0600`) แยกจากรหัสผ่าน
- ถ้าตั้งค่า 2FA ค้างกลางทาง ให้กลับมาที่ `/setup` แล้วใส่รหัสผ่านเพื่อขอ QR ใหม่
- บังคับเปิด 2FA ด้วย `SETUP_REQUIRE_2FA=true` (ค่าเริ่มต้น) — ปิดได้ถ้าจำเป็น
- หลังสร้างบัญชีแล้ว `/setup` จะปิดตัวเองและพาไป `/login`

### Login

- หน้า `/login` รับรหัสผ่าน → ถ้าเปิด 2FA จะขอรหัส 6 หลัก
- ตัวเลือก "จำฉัน" = 30 วัน, ไม่เลือก = 12 ชั่วโมง (`DASHBOARD_SESSION_DAYS` / `DASHBOARD_SESSION_HOURS`)
- **Rate limit ฝั่ง server** ทั้งรหัสผ่านและ TOTP (นับตาม IP):
  `LOGIN_MAX_FAILS=6` ครั้ง / `LOGIN_WINDOW=300s` → บล็อก `LOGIN_BLOCK=300s`
  และ `TOTP_MAX_FAILS=5` ครั้ง → บล็อก `TOTP_BLOCK=900s`
- Cookie เป็น `HttpOnly`, `SameSite=Lax`; `COOKIE_SECURE=false` (ค่าเริ่มต้น) ทำให้ใช้ผ่าน `http://` บน LAN/Tailscale ได้

---

## 5. ตั้งค่า `.env`

ไฟล์จริงคือ `dashboard/.env` (โหมด `0600`, อยู่ใน `.gitignore` — **ห้าม commit**)
เทมเพลตอยู่ที่ `dashboard/.env.example` คัดลอกแล้วแก้ค่า:

```bash
cp dashboard/.env.example dashboard/.env
chmod 600 dashboard/.env
```

> ค่า environment จริง (systemd `Environment=`) จะชนะไฟล์ `.env` เสมอ
> ถ้าเว้นว่าง ระบบจะใช้ค่า default ที่ระบุในตาราง

### ตารางค่า `.env`

| Key | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `DASHBOARD_BIND` | `0.0.0.0` | bind address (LAN + Tailscale) |
| `DASHBOARD_PORT` | `3001` | พอร์ตแดชบอร์ด |
| `DASHBOARD_USERNAME` | `admin` | username ของ admin (ใช้ตอน setup) |
| `COOKIE_SECURE` | `false` | `false` = HTTP ใช้ได้ / `true` = บังคับ HTTPS / `auto` = ตาม request |
| `DASHBOARD_SESSION_DAYS` | `30` | อายุ session เมื่อ "จำฉัน" |
| `DASHBOARD_SESSION_HOURS` | `12` | อายุ session เมื่อไม่จำ |
| `DASHBOARD_SESSION_SECRET` | *(สุ่มให้)* | กุญแจเซ็น cookie — เปลี่ยน = ทุกคนถูก logout |
| `PBKDF2_ITERATIONS` | `210000` | รอบ hash รหัสผ่าน (ขั้นต่ำ 100,000) |
| `LOGIN_MAX_FAILS` | `6` | จำนวนครั้งที่ล็อกอินผิดก่อนบล็อก |
| `LOGIN_WINDOW` | `300` | หน้าต่างนับวินาที |
| `LOGIN_BLOCK` | `300` | เวลาบล็อก (วินาที) |
| `TOTP_MAX_FAILS` | `5` | จำนวนครั้งที่รหัส 2FA ผิดก่อนบล็อก |
| `TOTP_WINDOW` | `300` | หน้าต่างนับของ TOTP |
| `TOTP_BLOCK` | `900` | เวลาบล็อก TOTP (วินาที) |
| `TOTP_ISSUER` | `LM Studio Dashboard` | ชื่อที่แสดงในแอป Authenticator |
| `SETUP_REQUIRE_2FA` | `true` | บังคับผูก 2FA ตอน setup |
| `LLAMA_SWAP_URL` | `http://127.0.0.1:1234` | ที่อยู่ llama-swap |
| `LLAMA_SWAP_BASE` | `~/local-ai-headless` | โฟลเดอร์โปรเจกต์ |
| `LLAMA_SWAP_RUNTIME` | `<base>/llama.cpp/llama-server` | path runtime |
| `LLAMA_SWAP_CONFIG` | `/etc/llama-swap/config.yaml` | config ที่ตัวสแกนสร้าง |
| `LLAMA_SWAP_REGISTRY` | `/etc/llama-swap/models.json` | registry โมเดล |
| `LLAMA_SWAP_SYNC` | `/usr/local/bin/llama-swap-sync` | ตัวซิงก์ (sudo NOPASSWD) |
| `LLAMA_SWAP_SCAN` | `<base>/llama-swap-scan.py` | ตัวสแกนสำรอง |
| `LLAMA_SWAP_FLAGS_SMALL` | `-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 16384 --jinja` | flags โมเดล ≤14B |
| `LLAMA_SWAP_FLAGS_LARGE` | `... -c 12288 --cache-reuse 256 ...` | flags โมเดล >14B |
| `MODELS_ROOT` | `~/.lmstudio/models` | ที่เก็บ GGUF |
| `MODEL_ROOTS` | *(ว่าง)* | เพิ่ม path คั่นด้วย comma |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama (ถ้าใช้) |
| `COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI |
| `COMFYUI_CHECKPOINTS` | `~/model local ai/ComfyUI/models/checkpoints` | โฟลเดอร์ checkpoint |
| `OPENRGB_BIN` | `/usr/bin/openrgb` | เปิด/ปิดไฟ RGB |
| `DASHBOARD_STATE` | `<dashboard>/state` | โฟลเดอร์ state (keys/usage/admin) |
| `DASHBOARD_USER` | *(invoking user)* | user เจ้าของ service (installer) |
| `TAILSCALE_AUTHKEY` | *(ว่าง)* | auth key สำหรับ `tailscale up` อัตโนมัติ |
| `TAILSCALE_HOSTNAME` | *(hostname)* | ชื่อใน tailnet |
| `REPO_URL` | *(ว่าง)* | ใช้ bootstrap จาก one-liner |
| `INSTALL_DIR` | `~/local-ai-headless` | ที่ติดตั้ง |
| `MOCK_GPU_TYPE` | *(ว่าง)* | `NVIDIA` / `AMD` / `CPU` |
| `OPENWEBUI_PORT` | `3000` | พอร์ต Open WebUI |
| `OPENWEBUI_IMAGE` | `ghcr.io/open-webui/open-webui:main` | image |
| `JWT_SECRET` | *(สุ่มให้)* | ใช้เป็น `WEBUI_SECRET_KEY` ของ Open WebUI |

---

## 6. โครงสร้างตัวติดตั้ง (5 stage)

`install.sh` เป็น orchestrator — แต่ละ stage รันแยกได้ (idempotent):

| Stage | ไฟล์ | ทำอะไร |
|---|---|---|
| 01 | `scripts/01_preflight.sh` | ตรวจ OS/kernel/bootloader/cmdline, CPU/RAM/ดิสก์, GPU (`DETECTED_GPU="${MOCK_GPU_TYPE:-$(lspci ...)}"`), บริการเดิม, พอร์ต, เครือข่าย — เขียนผลลง `.install-state` |
| 02 | `scripts/02_system_deps.sh` | ติดตั้ง base tools, AUR helper (`yay`/`paru`), ไดรเวอร์ตาม vendor (NVIDIA `nvidia-dkms`+`cuda`+`nvidia-container-toolkit`, AMD `mesa`/`vulkan-radeon`, Intel, CPU), docker — โหลด nvidia module และ `nvidia-ctk` (ข้ามใน mock) |
| 03 | `scripts/03_ai_backends.sh` | build llama.cpp (`GGML_CUDA`/`HIP`/CPU), ดาวน์โหลด llama-swap release, รัน `install-llama-swap-root.sh`, เปิด Open WebUI container (อ่าน `JWT_SECRET` จาก `.env`) |
| 04 | `scripts/04_network_headless.sh` | เปิด `sshd` + `tailscaled`, `tailscale up` ด้วย `TAILSCALE_AUTHKEY`, ปิด display manager, `set-default multi-user.target` (จำค่าเดิม), เปิดพอร์ต firewalld ถ้ามี |
| 05 | `scripts/05_dashboard_setup.sh` | สร้าง/รวม `.env` + สุ่ม secrets, สร้าง state dir `0700`, เขียน user unit, `enable --now`, ติดตั้ง sudoers (จำกัดคำสั่ง) + polkit rule, ตรวจ health |

ตัวอย่างรัน stage เดี่ยว:

```bash
sudo bash scripts/02_system_deps.sh
sudo DRY_RUN=1 bash scripts/05_dashboard_setup.sh
sudo bash scripts/05_dashboard_setup.sh
```

### สิทธิ์ที่ติดตั้งให้ (จำกัดมาก)

`/etc/sudoers.d/local-ai-headless` — NOPASSWD เฉพาะ:

```
/usr/bin/systemctl reboot
/usr/bin/systemctl poweroff
/usr/bin/systemctl restart llama-swap.service
/usr/local/bin/llama-swap-sync
/usr/bin/nvidia-smi
/usr/bin/cpupower
/usr/bin/renice
```

`/etc/polkit-1/rules.d/50-local-ai-headless.rules` — อนุญาตเฉพาะ user นี้ให้ reboot/power-off ผ่าน logind (ไม่ต้องกรอกรหัส)

---

## 7. ทดสอบบน VM / เครื่องไม่มี GPU

เหมาะสำหรับลองติดตั้ง/ทดสอบ UI โดยไม่ต้องมี GPU จริง:

```bash
./install.sh --mock-gpu --dry-run     # ดูทั้งหมดก่อน
./install.sh --mock-gpu               # ติดตั้งจริง (ข้ามไดรเวอร์, build llama.cpp แบบ CPU)
```

- `MOCK_GPU_TYPE=NVIDIA` → ติดตั้ง `/usr/local/bin/nvidia-smi` ปลอมที่รายงาน **RTX 3060 12 GB**
  รองรับตารางปกติ, `--query-gpu=... --format=csv,noheader[,nounits]`, `-L`, `--query-compute-apps`
- เปลี่ยนค่าปลอมได้ด้วย env: `MOCK_GPU_NAME`, `MOCK_GPU_MEMORY_MIB`, `MOCK_GPU_MEM_USED_MIB`
- ติดตั้ง/ถอด fake nvidia-smi เอง:

```bash
sudo bash scripts/setup_mock_gpu.sh
sudo bash scripts/setup_mock_gpu.sh --remove
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
```

- ใน VM จะไม่มีโมเดล GGUF — แดชบอร์ดจะขึ้น 0 โมเดล ถ้าต้องการทดสอบ flow ให้คัดลอกไฟล์ `.gguf` ไปที่ `~/.lmstudio/models`
- ทดสอบแบบไม่แตะ production (state/env ชั่วคราว):

```bash
DASHBOARD_STATE=/tmp/frtest/state DASHBOARD_PORT=3901 \
DASHBOARD_ENV_FILE=/tmp/frtest/env DASHBOARD_BIND=127.0.0.1 \
  python3 dashboard/server.py
```

---

## 8. รีเซ็ตรหัสผ่าน / ล้าง 2FA

```bash
sudo bash scripts/reset_2fa.sh                          # สุ่มรหัสใหม่ + ล้าง 2FA + invalidate sessions
sudo bash scripts/reset_2fa.sh --password 'MyNewPass123' # กำหนดรหัสเอง
sudo bash scripts/reset_2fa.sh --wipe                    # ลบบัญชีทั้งหมด → กลับไปหน้า /setup
sudo bash scripts/reset_2fa.sh --user youruser --no-restart
```

สิ่งที่สคริปต์ทำ:

- เขียน `state/admin.json` ใหม่ด้วย hash PBKDF2 (ไม่เก็บ plaintext)
- ลบ `state/totp.json` (ปิด 2FA) และ `state/session-secret` (ทุก session ถูก logout)
- restart `lmstudio-dashboard.service` ให้อัตโนมัติ (ยกเว้น `--no-restart`)
- `--wipe` จะลบ `admin.json` + `totp.json` + `session-secret` → เปิด `/setup` ใหม่ทั้งหมด

หลังรีเซ็ตให้เข้า `http://<IP>:3001/login` ด้วยรหัสใหม่ แล้วไปเปิด 2FA ใหม่ที่ **ตั้งค่า → ความปลอดภัย**

---

## 9. การใช้ Dashboard แต่ละแท็บ

แถบบน: สลับธีม (Industrial / Minimal / Classic), สลับภาษา (ไทย/อังกฤษ), **Unload All**, ลิงก์ Open WebUI, รีเฟรช, ออกจากระบบ

### ภาพรวม (Overview)
- จัดกลุ่มเป็น **AI Services Control** (Quick Switch, Runtime, Loaded models, Service) · **GPU & Hardware** · **System Telemetry** · **Live Logs** (tail จาก llama-swap)
- การ์ด GPU/VRAM/Generation/RAM/CPU/ดิสก์ + กราฟย้อนหลัง
- **Quick Switch** โหลดโมเดล preset ด้วยคลิกเดียว
- **Abort generation** หยุดคำตอบที่ค้าง
- การ์ด ComfyUI พร้อม Start/Stop

### โมเดล (Models)
- ค้นหา/กรอง loaded, LLM/Embedding
- **Load** — ตั้ง context (preset หรือพิมพ์เอง), GPU layers, flash attention, KV cache K/V, cache-reuse, CPU MoE layers, extra flags พร้อม **ประมาณการ VRAM/RAM สด** ก่อนโหลด
- **⚙ ตั้งค่า** — ค่าโหลด + Thinking/Sampling ต่อโมเดล
- **ลบโมเดล** — เฉพาะไฟล์ GGUF ปกติ ไม่แตะ symlink/blob/โมเดลที่โหลดอยู่
- ค่าโหลดถูกเก็บที่ `dashboard/state/model-configs/<model>.json` แล้ว resync ไป `/etc/llama-swap/config.yaml`

### แชท / Generate
- เลือกโมเดล, ตั้ง Thinking/System prompt/Temperature/Top P/Max tokens/Seed
- Enter = ส่ง, Shift+Enter = ขึ้นบรรทัดใหม่
- Telemetry สด: load time, prompt eval, TTFT, tok/s, tokens
- บันทึก usage ลงระบบเดียวกับ gateway

### รูปภาพ (ComfyUI)
- เปิด/ปิด ComfyUI จากเว็บ, สร้าง SDXL/FLUX.3, gallery, img2img
- ดาวน์โหลด/อัปโหลดคอมโพเนนต์ (checkpoint/unet/text_encoder/vae/lora) จาก URL ได้
- ต้องมี `COMFYUI_CHECKPOINTS` ชี้โฟลเดอร์โมเดลของ ComfyUI

### ดาวน์โหลด (Downloads)
- ค้นหาโมเดล GGUF จาก Hugging Face พร้อมประเมินว่า fit กับ VRAM
- ดาวน์โหลด/หยุด/ทำต่อ, เก็บงานไว้ใน `state/hf-jobs.json`

### API & Usage
- เปิด/ปิด gateway และการบังคับ API key
- สร้าง/ลบ/หมุน API key (scope `chat` / `full`), คัดลอกได้ตลอด
- Usage: tokens, TTFT, gen tok/s (ถ่วงน้ำหนักจาก `timings` จริง), แยกตามโมเดล/คีย์, กราฟ 30 วัน
- **ตัวกรองตาม key ทำงานฝั่ง server** (`?key=...`) ไม่ใช่กรองแถวฝั่ง client
- internal load/health probe ถูกบันทึกเป็น `internal: true` แต่ไม่นับในสถิติ

### Log
- ดึง log จาก `/logs` ของ llama-swap แบบ tail

### Terminal
- PTY/WebSocket เป็น shell ของ user จริง เปิดได้สูงสุด 3 tab (ต้อง login แล้วเท่านั้น)

### ตั้งค่า (Settings)
- ความปลอดภัย: เปลี่ยนรหัส, เปิด/ปิด 2FA, ดู otpauth URI
- Rescan/Resync โมเดล, Restart llama-swap
- **Power**: Reboot / Shutdown — ต้องพิมพ์ `REBOOT` หรือ `SHUTDOWN` ให้ตรง + ติ๊กยืนยัน แล้วยืนยันซ้ำใน **confirmation modal** (กล่องยืนยันกลางจอ) อีกครั้ง
- ตั้งค่า idle auto-unload, backup/restore (ไม่รวม secrets)

### ธีม
- **Industrial** (ค่าเริ่มต้น): Dark Industrial/Minimalist — พื้น `#09090b`, เส้นขอบ `1px solid #27272a`, มุมเหลี่ยม, ไม่มี gradient/glow/shadow, ตัวเลข monospace + `tabular-nums`, ข้อมูลหนาแน่นขึ้น และจัดกลุ่มการ์ดในหน้าภาพรวม
- **Minimal**: เทาถ่าน เส้นบาง เงาน้อย (UI เดิม)
- **Classic**: dark teal แบบ bento เดิม (UI เดิม)

ธีมทั้งสามใช้ markup/ID ชุดเดียวกัน — สลับได้ทันทีจากเมนูมุมขวาบน และจำค่าใน `localStorage` (`lmstudio.theme`)

### ภาษา (ไทย / อังกฤษ)
- ปุ่ม `TH`/`EN` บนแถบบน (และหน้า Login) สลับภาษาทันที จำค่าใน `localStorage` (`lmstudio.lang`)
- ครอบคลุมเมนูนำทาง, กลุ่มการ์ดหน้าภาพรวม, แผง Power และหน้า Login — เนื้อหาเชิงลึกของแต่ละแท็บยังเป็นภาษาไทย
- จำค่าใน `localStorage` (`lmstudio.theme`) และมีผลกับหน้า login ด้วย

---

## 10. API: gateway + llama-swap

```
Dashboard gateway (มี API key + นับ usage) : http://<IP>:3001/v1
llama-swap ตรง (ไม่มี auth, ไม่นับ usage)   : http://<IP>:1234/v1
```

### ผ่าน gateway

```bash
curl -N http://<DASHBOARD-IP>:3001/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer lmsd_...' \
  -d '{"model":"gemma-4-e4b-it","messages":[{"role":"user","content":"Hello"}],
       "stream":true,"stream_options":{"include_usage":true}}'
```

- ค่าเริ่มต้น: gateway **เปิด** และ **บังคับ API key**
- legacy `/api/v1/models` = alias อ่านรายการโมเดล
- native เดิม `/api/v1/chat`, `/api/v1/models/load`, `/api/v1/models/download` ถูกยกเลิก → **410**

### llama-swap ตรง

```bash
curl -s http://127.0.0.1:1234/health; echo
curl -s http://127.0.0.1:1234/api/version; echo
curl -s http://127.0.0.1:1234/v1/models | python3 -m json.tool | less
curl -s http://127.0.0.1:1234/running | python3 -m json.tool
curl -s -X POST http://127.0.0.1:1234/api/models/unload; echo   # คืน VRAM ทั้งหมด
curl -s http://127.0.0.1:1234/logs | tail -n 50
```

> Endpoint unload: แดชบอร์ดลอง `POST /unload` ก่อน แล้ว fallback `POST /api/models/unload` เมื่อได้ 404/405/501

### Power (ต้องมีสิทธิ์ sudoers)

```bash
# reboot — ต้องส่ง confirm + phrase ให้ตรง
curl -s -X POST http://127.0.0.1:3001/api/system/reboot \
  -H 'Content-Type: application/json' -b cookie.txt \
  -d '{"confirm":true,"phrase":"REBOOT"}'

# shutdown
curl -s -X POST http://127.0.0.1:3001/api/system/shutdown \
  -H 'Content-Type: application/json' -b cookie.txt \
  -d '{"confirm":true,"phrase":"SHUTDOWN"}'
```

ตอบ `403` ถ้ายังไม่มี NOPASSWD ของ `/usr/bin/systemctl reboot` / `poweroff` (ไม่สั่งงานจริง)

### สแกน/ซิงก์โมเดล

```bash
sudo /usr/local/bin/llama-swap-sync        # scan GGUF + refresh /etc/llama-swap/* + restart
sudo systemctl restart llama-swap.service
journalctl -u llama-swap.service -f
```

---

## 11. Open WebUI

- container `open-webui` พอร์ต 3000, `restart=unless-stopped`
- ต่อ llama-swap ผ่าน `http://host.docker.internal:1234/v1`
- ตั้ง `ollama.enable=false`, `models.base_models_cache=false` (อ่านรายการโมเดลสด)

ถ้าเห็นชื่อโมเดลแปลก (เช่น `qwen/qwen4-...`) หรือ 404 `no router for requested model`:

```bash
docker restart open-webui
```

อัปเดต image (สำรอง volume ก่อน):

```bash
docker run --rm -v open-webui:/data -v "$PWD/backups:/backup" alpine \
  tar czf /backup/open-webui-$(date +%F-%H%M).tar.gz -C /data .
docker pull ghcr.io/open-webui/open-webui:main
docker rm -f open-webui && ./scripts/03_ai_backends.sh   # หรือ docker run ... ตาม README
```

---

## 12. รีสตาร์ท / ดูแลระบบ

> แก้ `server.py` → restart Dashboard • แก้ `static/*` → hard refresh (`Ctrl+Shift+R`) ไม่ต้อง restart

```bash
# Dashboard (ใช้บ่อยสุด)
systemctl --user restart lmstudio-dashboard.service
systemctl --user status lmstudio-dashboard.service --no-pager -l
journalctl --user -u lmstudio-dashboard.service -n 50 --no-pager

# llama-swap
sudo systemctl restart llama-swap.service
systemctl is-active llama-swap.service
curl -s http://127.0.0.1:1234/health; echo

# Open WebUI
docker restart open-webui
docker ps --filter name=open-webui

# ComfyUI (ปกติปิดอยู่)
systemctl --user start comfyui.service
systemctl --user stop comfyui.service

# รีสตาร์ทเรียงลำดับตอนค้างหนัก
sudo systemctl restart llama-swap.service
docker restart open-webui
systemctl --user restart lmstudio-dashboard.service

# เช็คทั้งหมด
~/local-ai-headless/status.sh
```

รีบูตเครื่อง (headless — ทุก service กลับมาเอง ยกเว้น ComfyUI):

```bash
sudo reboot
```

หรือจาก Dashboard → ตั้งค่า → Power → รีบูตเครื่อง (พิมพ์ `REBOOT` + ติ๊กยืนยัน + ยืนยันใน modal)

ปิดเครื่องจาก Dashboard → ตั้งค่า → Power → ปิดเครื่อง (พิมพ์ `SHUTDOWN` + ติ๊กยืนยัน + ยืนยันใน modal)

### เช็กลิสต์หลังรีสตาร์ท

- [ ] `systemctl --user is-active lmstudio-dashboard.service` → `active`
- [ ] เปิด `:3001` แล้ว login + 2FA ผ่าน
- [ ] `curl -s http://127.0.0.1:1234/v1/models` เห็นโมเดลครบ
- [ ] Open WebUI ชื่อโมเดลไม่มี `/` แปลกปลอม
- [ ] usage/presets/ค่าโหลดเดิมไม่หาย (อยู่ใน `dashboard/state/`)

---

## 13. แก้ปัญหาเบื้องต้น

**เปิด Dashboard ไม่ได้ / หน้าขาว**

```bash
systemctl --user status lmstudio-dashboard.service --no-pager -l | head -20
journalctl --user -u lmstudio-dashboard.service -n 80 --no-pager
ss -ltnp | grep :3001
```

**ล็อกอินไม่ได้ ขึ้น 429**

- ถูก rate limit (กันเดารหัส) — รอตาม `LOGIN_BLOCK` (300s) หรือ `TOTP_BLOCK` (900s)
- รีเซ็ตได้ด้วย `sudo bash scripts/reset_2fa.sh`

**ลืมรหัส / มือถือหาย**

```bash
sudo bash scripts/reset_2fa.sh            # รหัสใหม่ + ล้าง 2FA
sudo bash scripts/reset_2fa.sh --wipe     # เริ่ม setup ใหม่ทั้งหมด
```

**ค้างที่หน้า /setup**

- ถ้าสร้างบัญชีแล้วแต่ยังไม่ยืนยัน TOTP → `SETUP_PENDING` จะพากลับมาขอ QR (ใส่รหัสผ่านเพื่อขอใหม่)
- ถ้าอยากเริ่มใหม่: `sudo bash scripts/reset_2fa.sh --wipe`

**แชทไม่ตอบ / ค้างโหลด**

```bash
curl -s http://127.0.0.1:1234/running | python3 -m json.tool
curl -s http://127.0.0.1:1234/health; echo
# ดู log ที่แท็บ Log หรือกด Unload All แล้วลองใหม่
```

**VRAM ไม่พอ**

- กด **Unload All**, ลด context, เพิ่ม CPU MoE layers (โมเดล MoE), หรือใช้ quantization ต่ำลง

**บันทึกค่า load แล้วขึ้น error ตัวช่วยเก่า / `resync.ok=false`**

```bash
sudo bash ~/local-ai-headless/install-llama-swap-root.sh
systemctl --user restart lmstudio-dashboard.service
```

**Extra flags มีอักขระคล้ายจุด (`•`) แล้วไม่ถูกแปลง**

- ตัวสแกนใน `/usr/local/bin` เก่า → รัน `install-llama-swap-root.sh` ซ้ำ (idempotent) แล้ว resync

**ปุ่ม Reboot / Shutdown ขึ้นว่าไม่มีสิทธิ์**

- ต้องมี NOPASSWD สำหรับ `/usr/bin/systemctl reboot` และ `/usr/bin/systemctl poweroff` ใน `/etc/sudoers.d/local-ai-headless`
- `shutdown` ใช้ endpoint `POST /api/system/shutdown` (body `{"confirm":true,"phrase":"SHUTDOWN"}`) — ถ้าไม่มีสิทธิ์จะตอบ `403` พร้อมคำแนะนำ ไม่สั่งปิดเครื่อง

- ตรวจ `/etc/sudoers.d/local-ai-headless` (ติดตั้งโดย stage 05 หรือ `install-llama-swap-root.sh`)
- **อย่าทดสอบด้วย `sudo -n /usr/bin/systemctl reboot`** เพราะรีบูตจริง — ใช้ `sudo -n -l` ดูสิทธิ์แทน

**ComfyUI ไม่ขึ้น**

```bash
systemctl --user status comfyui.service --no-pager -l | head -20
journalctl --user -u comfyui.service -n 120 --no-pager
curl -s http://127.0.0.1:8188/system_stats | head -c 200; echo
```

**รีบูตแล้ว SSH/Tailscale ไม่ต่อ**

```bash
systemctl status sshd tailscaled --no-pager | head -30
sudo systemctl restart tailscaled
tailscale status
# ต่อจอ/คีย์บอร์ดที่ console (TTY) ได้เสมอ — desktop ไม่ได้ถูกลบ
```

**stage ใดล้มเหลว**

- ดู `install.log` — รัน stage นั้นซ้ำได้เลย (idempotent) หรือรัน `--dry-run` เพื่อดูคำสั่ง

---

## 14. ความปลอดภัยเชิงเทคนิค

- **รหัสผ่าน admin**: PBKDF2-SHA256 210k รอบ + salt 16 bytes ใน `state/admin.json` (`0600`)
  ค่า `DASHBOARD_PASSWORD` เดิมใน `.env` ถูก migrate เป็น hash ครั้งเดียวแล้วลบออกจากไฟล์
- **2FA**: TOTP (SHA1/6 หลัก/30 วินาที) + recovery codes 10 ชุด (เก็บเป็น hash) ที่ `state/totp.json`
- **Session**: HMAC-SHA256 cookie (`state/session-secret`, 32 bytes) + fingerprint ของรหัสผ่าน
  เปลี่ยนรหัส/รีเซ็ต = session เดิมใช้ไม่ได้ทั้งหมด
- **Rate limit**: แยกตัวนับรหัสผ่านและ TOTP ตาม IP (ดูข้อ 5)
- **First-run gate**: ยังไม่มี admin → ทุก path ถูกบังคับ `/setup`; `/api/*` ตอบ 409, gateway `/v1/*` ใช้ API key ของตัวเอง
- **Secrets ไม่ขึ้น git**: `.gitignore` บล็อก `.env*` (ยกเว้น `.env.example`), `state/`, `*.db`, `*.sqlite*`, `admin.json`, `totp.json`, `session-secret`, `api-keys.json`, โมเดล (`*.gguf`, `*.safetensors`, …), `venv/`, `node_modules/`, `logs/`, `backups/`, `.install-state`
- **Sudoers แบบจำกัด** (ไม่ให้ sudo ทั้งหมด) + polkit เฉพาะ reboot/power-off
- **llama-swap ไม่มี auth** — ใช้เฉพาะ LAN/Tailscale
- **Backup JSON** ที่ export จากเว็บไม่มี secrets (`secrets_included: false`)

---

## 15. ไฟล์และโฟลเดอร์

```
arch-ai-server-dashboard/
├── install.sh                    # ตัวติดตั้งหลัก (sudo ครั้งเดียว, --dry-run/--mock-gpu)
├── scripts/
│   ├── lib.sh                    # helper ร่วม (log, run, env_set, GPU detect, pacman/AUR)
│   ├── 01_preflight.sh           # audit ฮาร์ดแวร์/OS/บริการ
│   ├── 02_system_deps.sh         # แพ็กเกจ + ไดรเวอร์ + docker
│   ├── 03_ai_backends.sh         # llama.cpp + llama-swap + Open WebUI
│   ├── 04_network_headless.sh    # sshd + tailscale + ปิด DM
│   ├── 05_dashboard_setup.sh     # .env/secrets + service + sudoers/polkit
│   ├── setup_mock_gpu.sh         # nvidia-smi ปลอมสำหรับ VM
│   └── reset_2fa.sh              # รีเซ็ตรหัส/ล้าง 2FA
├── dashboard/
│   ├── server.py                 # backend ทั้งหมด (stdlib ล้วน)
│   ├── .env.example              # เทมเพลตค่า environment (commit ได้)
│   ├── .env                      # ค่าจริง + secrets (0600, ห้าม commit)
│   ├── state/                    # admin.json, totp.json, session-secret, api-keys.json,
│   │                             # usage.jsonl, presets.json, model-configs/, images/
│   └── static/                   # index.html, login.html, setup.html, app.js, style.css
├── install-llama-swap-root.sh    # ติดตั้ง llama-swap system service + sudoers (ต้อง sudo)
├── install-root.sh / revert-root.sh   # ตั้ง/ย้อน boot target (legacy, installer ทำแทนแล้ว)
├── llama-swap-scan.py            # สแกน GGUF → config/registry (ติดตั้งเป็น /usr/local/bin/llama-swap-scan)
├── llama-swap-sync.sh            # scan + refresh + restart (ติดตั้งเป็น /usr/local/bin/llama-swap-sync)
├── llama-swap-config.yaml        # staging config (ก่อนติดตั้ง system service)
├── llama-swap-models.json        # staging registry
├── lmstudio-dashboard.service    # user unit ของ Dashboard
├── comfyui.service               # user unit ของ ComfyUI
├── status.sh                     # สรุปสถานะทั้ง stack
├── .gitignore                    # กัน secrets/โมเดล/logs ขึ้น git
└── logs/ , backups/              # ไม่ commit
```

ไฟล์ที่ตัวติดตั้งสร้างนอก repo:
`/usr/local/bin/{llama-swap,llama-swap-scan,llama-swap-sync,llama-server}`,
`/etc/llama-swap/{config.yaml,models.json}`,
`/etc/systemd/system/llama-swap.service`,
`/etc/sudoers.d/local-ai-headless`,
`/etc/polkit-1/rules.d/50-local-ai-headless.rules`,
`~/.config/systemd/user/lmstudio-dashboard.service`

ไม่มีไฟล์โมเดลหรือข้อมูลผู้ใช้เดิมถูกลบ — การติดตั้งเขียนทับเฉพาะไฟล์ที่สคริปต์สร้างเอง

---

*แก้ `server.py` แล้วอย่าลืม: `systemctl --user restart lmstudio-dashboard.service`*
