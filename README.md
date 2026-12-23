# Arch AI Server Dashboard — Headless Local AI

แดชบอร์ดควบคุมเครื่อง AI แบบ **headless** (ไม่ต้องต่อจอ) บน Arch Linux:

- **llama-swap + CUDA llama.cpp** เป็น backend หลัก (OpenAI-compatible, พอร์ต 1234)
- **Dashboard** (Python ล้วน ไม่มี dependency) สำหรับจัดการโมเดล, แชท, telemetry, API key/usage, รูปภาพ (ComfyUI), log, terminal — รันเป็น user service `arch-ai-dashboard.service`
- **Open WebUI** (Docker) สำหรับแชททั่วไป ต่อ llama-swap ตัวเดียวกัน (optional)
- **คอมโพเนนต์เสริมแบบเลือกติดตั้ง**: Open WebUI, ComfyUI, OpenRGB, **Strata** (backend ทางเลือกสำหรับโมเดลบางสถาปัตยกรรม ใช้พอร์ตแยกค่าเริ่มต้น `8080`) และ **Tailscale** (เครือข่ายส่วนตัว ล็อกอินผ่านแท็บ Tailscale ใน Dashboard ได้) — ดู `--with-*` และแผง Components ใน Dashboard
- ระบบล็อกอิน **admin คนเดียว + TOTP 2FA (ไม่บังคับ) + recovery codes** — เปิดใช้ 2FA ตอนติดตั้งหรือภายหลังก็ได้
- **ตัวติดตั้งคำสั่งเดียว** (`install.sh`) ที่สแกนฮาร์ดแวร์ ติดตั้งไดรเวอร์/แพ็กเกจ แล้วเปิดใช้ได้ทันที

> 🧪 **Experimental — AI-assisted project**
> โปรเจกต์นี้เป็นงานทดลองส่วนตัว พัฒนาและปรับปรุงโดยได้รับความช่วยเหลือจาก AI (AI-assisted development) ภายใต้การดูแลและตรวจสอบของผู้ดูแลโปรเจกต์ — โค้ดและสคริปต์อาจมีการเปลี่ยนแปลงได้บ่อย โปรดอ่าน ทำความเข้าใจ และทดสอบในสภาพแวดล้อมที่ปลอดภัยก่อนนำไปใช้กับระบบสำคัญ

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
| Tailscale (`tailscaled`, optional) | — | system service | เครือข่ายส่วนตัว (แนะนำแทน port-forward) — ติดตั้งด้วย `--with-tailscale` แล้วล็อกอินในแท็บ Tailscale |
| Docker | — | system daemon | รัน Open WebUI |
| Open WebUI | 3000 | container `open-webui` (`restart=unless-stopped`) | หน้าแชทสำเร็จรูป |
| **llama-swap** | 1234 | `llama-swap.service` (system) | router โหลด/สลับโมเดลทีละตัว, คืน VRAM |
| **Dashboard** | 3001 | `arch-ai-dashboard.service` (user) | เว็บควบคุมหลัก |
| ComfyUI | 8188 | `comfyui.service` (user, ปกติปิด) | สร้างรูป SDXL/FLUX |
| Ollama (ถ้าเปิด) | 11434 | system service | ไม่ใช่ backend หลักแล้ว |
| Strata (ถ้าเปิด) | 8080 (แยกได้ด้วย `--port`) | `strata serve` (optional) | backend ทางเลือกสำหรับโมเดลที่รองรับ |
| OpenRGB | — | คำสั่ง `openrgb` (optional) | ควบคุมไฟ RGB |

โมเดล `.gguf` อ่านจาก `~/.local/share/arch-local-ai/models` (ค่าเริ่มต้นของ `MODELS_DIR`) — llama-swap auto-load เมื่อมี request แรก และสลับทีละโมเดลเพื่อคืน VRAM

---

## 2. ติดตั้งเครื่องใหม่ด้วยคำสั่งเดียว

### สิ่งที่ต้องมี

- Arch Linux (base install ที่ boot ด้วย systemd-boot, GRUB หรือ limine)
- ผู้ใช้ปกติที่อยู่ในกลุ่ม `wheel` ( installer จะขอ sudo ครั้งเดียว )
- เน็ตเวิร์กที่ต่อถึง `archlinux.org` และ `github.com`
- ดิสก์ว่างอย่างน้อย ~20 GB (ไม่รวมไฟล์โมเดล)
- `whiptail` หรือ `dialog` สำหรับเมนูเลือกคอมโพเนนต์แบบ interactive — ถ้ายังไม่มี installer จะติดตั้ง `libnewt` (whiptail) ให้ผ่าน `pacman -S --needed --noconfirm` หรือ fallback เป็นเมนูข้อความอัตโนมัติ

### ติดตั้ง

```bash
git clone git@github.com:NiNE99410/arch-ai-server-dashboard.git ~/arch-ai-server-dashboard
cd ~/arch-ai-server-dashboard
./install.sh
```

ตัวติดตั้งจะ:

1. **ขอ sudo ครั้งเดียว** (`sudo -v` + keepalive เบื้องหลัง)
2. แสดง **หน้าเลือก optional components** (เฉพาะเมื่อรันใน terminal แบบ interactive และไม่ได้ใส่ `--yes`) — ค่า `--with-*` / `--without-*` ที่ส่งมาจะถูกเลือกไว้ให้แล้ว; ถ้าไม่มี `whiptail`/`dialog` จะติดตั้ง `libnewt` ให้ หรือใช้เมนูข้อความแทน
3. รัน 5 stage ตามลำดับ (ดู [ข้อ 6](#6-โครงสร้างตัวติดตั้ง-5-stage)) — stage 04 จะรัน `ssh-keygen -A` สร้าง SSH host keys ที่ยังไม่มีก่อนตรวจ `sshd -t` (เครื่อง Arch ใหม่มักยังไม่มี host keys)
4. สร้าง `dashboard/.env` พร้อมสุ่ม `DASHBOARD_SESSION_SECRET` และ `JWT_SECRET` (`openssl rand -hex 32`)
5. เขียน log ทั้งหมดลง `install.log`

> ถ้าต้องการติดตั้งแบบไม่ถามอะไรเลย (เช่น automation) ให้ใช้ `--yes`:
> `./install.sh --yes --with-tailscale`

### flags ที่ใช้บ่อย

```bash
./install.sh --dry-run            # แสดงทุกคำสั่งที่จะทำ ไม่แก้อะไรเลย
./install.sh --mock-gpu           # VM/no-GPU: nvidia-smi ปลอม (RTX 3060 12 GB)
./install.sh --mock-gpu=AMD       # จำลอง vendor อื่น
./install.sh --cpu                # บังคับ CPU-only
./install.sh --skip-llama-cpp     # ใช้ llama-server ที่มีอยู่ ไม่ build ใหม่
./install.sh --yes                # ไม่ถามยืนยัน + ข้ามหน้าเลือก optional components
./install.sh --stages=01,02       # รันเฉพาะบาง stage (ทำซ้ำได้)
# คอมโพเนนต์เสริมเป็นตัวเลือก (ค่าเริ่มต้น = ไม่ติดตั้ง):
./install.sh --with-openwebui     # เปิดใช้ Open WebUI container (stage 03)
./install.sh --with-comfyui       # ติดตั้ง ComfyUI (clone + venv/pip, ยังไม่ enable)
./install.sh --with-openrgb       # เปิดใช้การควบคุมไฟ RGB (OpenRGB)
./install.sh --with-strata        # ติดตั้ง/อัปเดต Strata Terminal (ไม่โหลดโมเดลอัตโนมัติ)
./install.sh --with-tailscale     # ติดตั้ง/เปิด tailscaled + ตั้ง operator (ล็อกอินทีหลังใน Dashboard → Tailscale)
./install.sh --yes --with-tailscale  # เหมือนด้านบน แต่ไม่แสดงเมนู (unattended)
./install.sh --without-openwebui --without-comfyui --without-openrgb --without-strata --without-tailscale   # ปิดชัดเจน (default)
```

> `--with-*` / `--without-*` ไม่ได้ข้ามเมนูอีกต่อไป — ใน terminal แบบ interactive เมนูจะยังเปิดโดยเลือกค่าเหล่านี้ไว้ให้แล้ว; ใช้ `--yes` เมื่อต้องการข้ามเมนูทั้งหมด

### environment ที่ตัวติดตั้งอ่าน

```bash
MOCK_GPU_TYPE=NVIDIA          # NVIDIA | AMD | INTEL | CPU
TAILSCALE_AUTHKEY=tskey-...   # ใช้เมื่อ INSTALL_TAILSCALE=1; เว้นว่าง = ล็อกอินทีหลังใน Dashboard
TAILSCALE_HOSTNAME=ai-box
DASHBOARD_USER=youruser       # user ที่เป็นเจ้าของ stack
DASHBOARD_PORT=3001
INSTALL_DIR=~/arch-ai-server-dashboard
REPO_URL=git@github.com:NiNE99410/arch-ai-server-dashboard.git
SKIP_LLAMA_CPP=1
INSTALL_OPENWEBUI=0           # 1 = ติดตั้ง Open WebUI (optional, default 0)
INSTALL_COMFYUI=0             # 1 = ติดตั้ง ComfyUI (optional, default 0)
INSTALL_OPENRGB=0             # 1 = เปิดใช้ OpenRGB (optional, default 0)
INSTALL_STRATA=0              # 1 = ติดตั้ง Strata (optional, default 0)
INSTALL_TAILSCALE=0           # 1 = ติดตั้ง/เปิด Tailscale (optional, default 0)
STRATA_PORT=8080              # พอร์ตแยกของ Strata (ค่าเริ่มต้น 8080)
COMFYUI_DIR=                  # default: ~/model local ai/ComfyUI
```

### หลังติดตั้ง

- เปิด `http://<IP>:3001/setup` สร้าง admin และเลือกเปิด 2FA ได้ตามต้องการ (ดูข้อ 4)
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
gh repo clone NiNE99410/arch-ai-server-dashboard ~/arch-ai-server-dashboard
cd ~/arch-ai-server-dashboard && ./install.sh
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
3. **2FA เป็นตัวเลือก ไม่บังคับ** (ค่าเริ่มต้น):
   - **ไม่ติ๊ก** ช่อง “เปิดใช้ Two-Factor (2FA) ตอนนี้ (ไม่บังคับ)” → สร้างบัญชีและเข้าแดชบอร์ดได้ทันที (เปิด 2FA ภายหลังที่ **ตั้งค่า → ความปลอดภัย**)
   - **ติ๊ก** ช่องนี้ → ระบบสร้าง TOTP secret + **QR Code** (สร้างฝั่ง server ด้วย `qrencode`) ให้สแกนด้วย Google Authenticator / Aegis / 1Password แล้วกรอกรหัส 6 หลัก
4. เมื่อเปิดใช้ 2FA ระบบแสดง **recovery codes 10 ชุด** (ใช้ได้ครั้งละ 1 ครั้ง) — บันทึกทันที จะไม่แสดงซ้ำ

รายละเอียด:

- บัญชีถูกเก็บที่ `dashboard/state/admin.json` (โหมด `0600`) เป็น **PBKDF2-SHA256 hash 210,000 รอบ** — ไม่มี plaintext บนดิสก์
- TOTP เก็บที่ `dashboard/state/totp.json` (โหมด `0600`) แยกจากรหัสผ่าน
- ถ้าตั้งค่า 2FA ค้างกลางทาง ให้กลับมาที่ `/setup` แล้วใส่รหัสผ่านเพื่อขอ QR ใหม่
- ค่าเริ่มต้น `SETUP_REQUIRE_2FA=false` (2FA เป็นตัวเลือก) — ตั้งเป็น `true` หากต้องการบังคับเปิด 2FA ตอน setup
- หลังสร้างบัญชีแล้ว `/setup` จะปิดตัวเองและพาไป `/login` (หรือเข้าแดชบอร์ดทันทีเมื่อไม่ได้เปิด 2FA)
- หน้า **ตั้งค่า → ความปลอดภัย** มีปุ่ม **สร้างรหัสกู้คืนใหม่** (ต้องยืนยันรหัสผ่าน + รหัส 2FA/กู้คืน) และ **ออกจากระบบ** มีทั้งในแถบด้านข้างและแถบด้านบน

### Login

- หน้า `/login` รับรหัสผ่าน → ถ้าเปิด 2FA จะขอรหัส 6 หลัก หรือ **รหัสกู้คืน** (ใช้ได้ครั้งละ 1 รหัส)
- ถ้าเข้าไม่ได้ให้รัน `sudo bash scripts/reset_2fa.sh` บนเครื่องเซิร์ฟเวอร์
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
| `TOTP_ISSUER` | `Arch Local AI Dashboard` | ชื่อที่แสดงในแอป Authenticator |
| `SETUP_REQUIRE_2FA` | `false` | บังคับผูก 2FA ตอน setup (ค่าเริ่มต้น: ไม่บังคับ) |
| `LLAMA_SWAP_URL` | `http://127.0.0.1:1234` | ที่อยู่ llama-swap |
| `LLAMA_SWAP_BASE` | *(auto: repo root)* | โฟลเดอร์โปรเจกต์ (เดาจากตำแหน่ง `dashboard/server.py`) |
| `LLAMA_SWAP_RUNTIME` | `<base>/llama.cpp/llama-server` | path runtime |
| `LLAMA_SWAP_CONFIG` | `/etc/llama-swap/config.yaml` | config ที่ตัวสแกนสร้าง |
| `LLAMA_SWAP_REGISTRY` | `/etc/llama-swap/models.json` | registry โมเดล |
| `LLAMA_SWAP_SYNC` | `/usr/local/bin/llama-swap-sync` | ตัวซิงก์ (sudo NOPASSWD) |
| `LLAMA_SWAP_SCAN` | `<base>/llama-swap-scan.py` | ตัวสแกนสำรอง |
| `LLAMA_SWAP_FLAGS_SMALL` | `-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 16384 --jinja` | flags โมเดล ≤14B |
| `LLAMA_SWAP_FLAGS_LARGE` | `... -c 12288 --cache-reuse 256 ...` | flags โมเดล >14B |
| `MODELS_DIR` | `~/.local/share/arch-local-ai/models` | ที่เก็บ GGUF (ใช้ทั้งดาวน์โหลดและสแกน; `MODELS_ROOT` เป็นชื่อเดิมที่ยังรองรับ) |
| `MODEL_ROOTS` | *(ว่าง)* | เพิ่ม path คั่นด้วย comma |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama (ถ้าใช้) |
| `COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI |
| `COMFYUI_CHECKPOINTS` | `~/model local ai/ComfyUI/models/checkpoints` | โฟลเดอร์ checkpoint |
| `OPENRGB_BIN` | `/usr/bin/openrgb` | เปิด/ปิดไฟ RGB |
| `DASHBOARD_STATE` | `<dashboard>/state` | โฟลเดอร์ state (keys/usage/admin) |
| `DASHBOARD_USER` | *(invoking user)* | user เจ้าของ service (installer) |
| `TAILSCALE_AUTHKEY` | *(ว่าง)* | auth key สำหรับ `tailscale up` อัตโนมัติ (ใช้เมื่อ `INSTALL_TAILSCALE=1`; เว้นว่าง = ล็อกอินผ่านแท็บ Tailscale) |
| `TAILSCALE_HOSTNAME` | *(hostname)* | ชื่อใน tailnet |
| `DASHBOARD_TAILSCALE_LOGIN_TIMEOUT_SEC` | `600` | timeout ของ background job `tailscale up` ในแท็บ Tailscale (ขั้นต่ำ 30 วิ) |
| `REPO_URL` | *(ว่าง)* | ใช้ bootstrap จาก one-liner |
| `INSTALL_DIR` | `~/arch-ai-server-dashboard` | ที่ติดตั้ง |
| `MOCK_GPU_TYPE` | *(ว่าง)* | `NVIDIA` / `AMD` / `CPU` |
| `OPENWEBUI_PORT` | `3000` | พอร์ต Open WebUI |
| `OPENWEBUI_IMAGE` | `ghcr.io/open-webui/open-webui:main` | image |
| `INSTALL_OPENWEBUI` | `0` | ตัวเลือกติดตั้ง Open WebUI (0 = ไม่ติดตั้ง) |
| `INSTALL_COMFYUI` | `0` | ตัวเลือกติดตั้ง ComfyUI (0 = ไม่ติดตั้ง) |
| `INSTALL_OPENRGB` | `0` | ตัวเลือกเปิดใช้ OpenRGB (0 = ไม่ติดตั้ง) |
| `INSTALL_STRATA` | `0` | ตัวเลือกติดตั้ง Strata (0 = ไม่ติดตั้ง) |
| `INSTALL_TAILSCALE` | `0` | ตัวเลือกติดตั้ง/เปิดใช้ Tailscale (0 = ไม่ติดตั้ง) |
| `STRATA_BIN` | `~/.local/bin/strata` | path ของ executable Strata |
| `STRATA_PORT` | `8080` | พอร์ตเริ่มต้นที่ส่งให้ `strata serve --port` (แยกจาก llama-swap `1234`) |
| `STRATA_URL` | `http://127.0.0.1:8080` | URL ที่ Dashboard ใช้ตรวจสอบ/เชื่อมต่อ Strata |
| `STRATA_PROFILE` | *(ว่าง)* | ชื่อ saved profile หรือ path ของ `strata-*.json` ที่ใช้แทนค่าที่บันทึกใน model config (ถ้าเว้นว่างจะค้นหาอัตโนมัติ) |
| `STRATA_PROFILE_DIR` | `~/.config/strata/profiles` | โฟลเดอร์เก็บ saved profile ของ Strata |
| `STRATA_INSTALL_DIR` | *(ตรวจจาก executable/ข้อมูล Strata)* | ระบุโฟลเดอร์ติดตั้งที่มี `strata-*.json` ชัดเจน (จำกัดการค้นหาเฉพาะโฟลเดอร์นี้) |
| `STRATA_MODELS_DIR` | *(ตรวจจากโฟลเดอร์โมเดล Strata)* | เพิ่มโฟลเดอร์ค้นหา GGUF สำหรับสร้าง run config อัตโนมัติ |
| `STRATA_DATA_DIR` | *(ตรวจจากข้อมูล Strata)* | โฟลเดอร์ข้อมูล Strata (ค้นหา `models/` และ `install/` เพิ่ม) |
| `STRATA_PROVISION_SCAN_TIMEOUT_SEC` | `30` | timeout ของ `strata scan --output json` ต่อไฟล์ก่อนสร้าง run config (ขั้นต่ำ 1 วิ) |
| `STRATA_PROVISION_INSTALL_TIMEOUT_SEC` | `1800` | timeout ของ `strata install --yes --no-start` ตอนสร้าง run config อัตโนมัติ (ขั้นต่ำ 5 วิ) |
| `STRATA_PROVISION_DISCOVERY_MAX_DEPTH` | `6` | ความลึกสูงสุดในการค้นหาไฟล์ GGUF (0–12) |
| `STRATA_PROVISION_DISCOVERY_MAX_ENTRIES` | `4000` | จำนวน entry สูงสุดที่สแกนต่อการค้นหาไฟล์ GGUF (50–20000) |
| `COMFYUI_DIR` | `~/model local ai/ComfyUI` | ที่ clone/ติดตั้ง ComfyUI |
| `JWT_SECRET` | *(สุ่มให้)* | ใช้เป็น `WEBUI_SECRET_KEY` ของ Open WebUI |
| `DASHBOARD_LOG_DIR` | `<base>/logs` | โฟลเดอร์ log แยกหมวด + rotation |
| `DASHBOARD_LOG_MAX_BYTES` | `5242880` | ขนาดสูงสุดต่อไฟล์ log ก่อนหมุน (ขั้นต่ำ 64 KiB) |
| `DASHBOARD_LOG_MAX_AGE_DAYS` | `14` | ลบ log เก่ากว่ากี่วัน |
| `DASHBOARD_LOG_BACKUPS` | `5` | จำนวนไฟล์หมุนที่เก็บไว้ |
| `DASHBOARD_POWER_DB` | `<state>/power.db` | SQLite เก็บ sample กำลังไฟ (ไม่เก็บใน RAM) |
| `DASHBOARD_POWER_SAMPLE_SEC` | `15` | คาบเก็บ sample กำลังไฟ (ขั้นต่ำ 2 วิ) |
| `DASHBOARD_POWER_RETENTION_DAYS` | `400` | ระยะเก็บ sample (ขั้นต่ำ 7 วัน) |
| `DASHBOARD_POWER_CPU_IDLE_W` / `CPU_MAX_W` / `BASE_W` | `10` / `58` / `35` | ค่าประมาณ CPU และ base ของเครื่อง |
| `DASHBOARD_DOWNLOAD_MAX_RETRIES` | `5` | จำนวน retry สูงสุดเมื่อเน็ตหลุด |
| `DASHBOARD_DOWNLOAD_RETRY_BASE_SEC` / `MAX_SEC` | `1.5` / `30` | backoff แบบทวีคูณ |
| `DASHBOARD_DOWNLOAD_SPACE_MARGIN_MB` | `256` | พื้นที่ว่างสำรองก่อนเริ่มดาวน์โหลด (ขั้นต่ำ 16 MiB) |
| `DASHBOARD_HEALTH_INTERVAL_SEC` | `30` | คาบตรวจสุขภาพ llama-swap |
| `DASHBOARD_HEALTH_FAIL_THRESHOLD` | `3` | จำนวน fail ติดกันก่อนแจ้งเตือน/รีสตาร์ท |
| `DASHBOARD_HEALTH_AUTO_RESTART` | `true` | auto-restart เมื่อตรวจพบว่าค้าง/ล่ม |
| `DASHBOARD_HEALTH_CHECK_TIMEOUT_SEC` | `5` | timeout ต่อ probe (จับกรณีค้าง) |
| `DASHBOARD_HEALTH_RESTART_COOLDOWN_SEC` | `180` | เว้นระยะก่อนรีสตาร์ทซ้ำ |
| `DASHBOARD_REPO_DIR` | *(auto: repo root)* | git checkout ที่ใช้ update/rollback (เดาจากตำแหน่ง `dashboard/server.py`) |
| `DASHBOARD_RESTART_ENABLED` | `true` | `false` = ปิด restart hook ทั้งหมด (สำหรับ test) |
| `DASHBOARD_CHALLENGE_TTL_SEC` | `120` | อายุ challenge token ของ reset/delete-AI |
| `DASHBOARD_MCP_ENABLED` | `true` | เปิดรับ `X-MCP-Token` สำหรับ MCP แบบอ่านอย่างเดียว |
| `DASHBOARD_MCP_ALLOW_TAILSCALE` | `true` | อนุญาต Tailscale (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) |
| `MCP_TOKEN` / `MCP_TOKEN_FILE` | *(สุ่มที่ `<state>/mcp-token` 0600)* | token สำหรับ MCP |
| `MCP_DASHBOARD_URL` / `MCP_HTTP_TIMEOUT_SEC` | `http://127.0.0.1:3001` / `20` | ค่าฝั่ง `mcp_server.py` |

---

## 6. โครงสร้างตัวติดตั้ง (5 stage)

`install.sh` เป็น orchestrator — แต่ละ stage รันแยกได้ (idempotent):

| Stage | ไฟล์ | ทำอะไร |
|---|---|---|
| 01 | `scripts/01_preflight.sh` | ตรวจ OS/kernel/bootloader/cmdline, CPU/RAM/ดิสก์, GPU (`DETECTED_GPU="${MOCK_GPU_TYPE:-$(lspci ...)}"`), บริการเดิม, พอร์ต, เครือข่าย — เขียนผลลง `.install-state` |
| 02 | `scripts/02_system_deps.sh` | สแกน GPU ก่อนติดตั้งไดรเวอร์, ติดตั้ง base tools (`openssh`), AUR helper (`yay`/`paru`), ไดรเวอร์ตาม vendor (NVIDIA `nvidia-dkms`+`cuda`+`nvidia-container-toolkit`, AMD `mesa`/`vulkan-radeon`, Intel, CPU), ตรวจ/build DKMS ให้ครบทุก kernel ก่อน `mkinitcpio -P`, userspace ของ GPU รองในเครื่อง hybrid, docker — โหลด nvidia module และ `nvidia-ctk` (ข้ามใน mock) |
| 03 | `scripts/03_ai_backends.sh` | build llama.cpp (`GGML_CUDA`/`HIP`/CPU), ดาวน์โหลด llama-swap release, รัน `install-llama-swap-root.sh`; Open WebUI + ComfyUI + OpenRGB + Strata + Tailscale เป็น **optional** (ข้ามโดย default เว้นแต่สั่ง `--with-openwebui` / `--with-comfyui` / `--with-openrgb` / `--with-strata` / `--with-tailscale`) รองรับ `COMPONENTS_ONLY=1` และ dry-run |
| 04 | `scripts/04_network_headless.sh` | เปิด `sshd` (รัน `ssh-keygen -A` สร้าง host keys ที่ยังไม่มีก่อน `sshd -t`); ถ้า `--with-tailscale` จะติดตั้ง/เปิด `tailscaled`, ตั้ง operator เป็น user ของ Dashboard, แล้ว `tailscale up` ด้วย `TAILSCALE_AUTHKEY` (ถ้าไม่ตั้ง key จะข้ามไปล็อกอินในแท็บ Tailscale); ปิด display manager, `set-default multi-user.target` (จำค่าเดิม), เปิดพอร์ต firewalld ถ้ามี |
| 05 | `scripts/05_dashboard_setup.sh` | สร้าง/รวม `.env` + สุ่ม secrets + auto-fill path keys (`DASHBOARD_REPO_DIR`, `MODELS_DIR`, `INSTALL_DIR`, `DASHBOARD_LOG_DIR`, `TOTP_ISSUER`), สร้าง state/logs/models dirs, เขียน user unit `arch-ai-dashboard.service`, `enable --now`, ติดตั้ง sudoers (`/etc/sudoers.d/arch-ai-dashboard`) + polkit rule, ตรวจ health |

ตัวอย่างรัน stage เดี่ยว:

```bash
sudo bash scripts/02_system_deps.sh
sudo DRY_RUN=1 bash scripts/05_dashboard_setup.sh
sudo bash scripts/05_dashboard_setup.sh
```

### สิทธิ์ที่ติดตั้งให้ (จำกัดมาก)

`/etc/sudoers.d/arch-ai-dashboard` — NOPASSWD เฉพาะ:

```
/usr/bin/systemctl reboot
/usr/bin/systemctl poweroff
/usr/bin/systemctl restart llama-swap.service
/usr/local/bin/llama-swap-sync
/usr/local/bin/ai-stack-uninstall
/usr/bin/nvidia-smi
/usr/bin/cpupower
/usr/bin/renice
```

`/etc/polkit-1/rules.d/50-arch-ai-dashboard.rules` — อนุญาตเฉพาะ user นี้ให้ reboot/power-off ผ่าน logind (ไม่ต้องกรอกรหัส)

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

- ใน VM จะไม่มีโมเดล GGUF — แดชบอร์ดจะขึ้น 0 โมเดล ถ้าต้องการทดสอบ flow ให้คัดลอกไฟล์ `.gguf` ไปที่ `~/.local/share/arch-local-ai/models`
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
- restart `arch-ai-dashboard.service` ให้อัตโนมัติ (ยกเว้น `--no-restart`)
- `--wipe` จะลบ `admin.json` + `totp.json` + `session-secret` → เปิด `/setup` ใหม่ทั้งหมด

หลังรีเซ็ตให้เข้า `http://<IP>:3001/login` ด้วยรหัสใหม่ แล้วไปเปิด 2FA ใหม่ที่ **ตั้งค่า → ความปลอดภัย**

---

## 9. การใช้ Dashboard แต่ละแท็บ

แถบบน: สลับธีม (Minimal / Classic), สลับภาษา (ไทย/อังกฤษ), **Unload All**, ลิงก์ Open WebUI, รีเฟรช, ออกจากระบบ

### ภาพรวม (Overview)
- การ์ด GPU/VRAM/Generation/RAM/CPU/ดิสก์ + กราฟย้อนหลัง
- **Quick Switch** โหลดโมเดล preset ด้วยคลิกเดียว
- **Abort generation** หยุดคำตอบที่ค้าง
- การ์ด ComfyUI พร้อม Start/Stop
- **Components**: แผงจัดการคอมโพเนนต์เสริม (Ollama, Open WebUI, ComfyUI, OpenRGB, Strata, Tailscale) ตรวจสถานะ/เวอร์ชัน, ติดตั้ง/อัปเดต/ถอนแบบ dry-run ได้ผ่าน `GET /api/components/status`, `POST /api/components/install`, `POST /api/components/update` และ `POST /api/components/uninstall`

### Tailscale (optional)
- เป็นคอมโพเนนต์เสริม (ปิดไว้เป็นค่าเริ่มต้น) — ติดตั้งจากแท็บ **Tailscale** หรือแผง Components หรือ `./install.sh --with-tailscale`
- แท็บ **Tailscale** แสดงสถานะ `tailscaled`/backend, Tailscale IP, hostname, MagicDNS, tailnet, peers, version และ service (poll ทุก 3 วินาทีเฉพาะตอนเปิดแท็บ) — ถ้ายังไม่ได้ติดตั้งมีปุ่มติดตั้งในแท็บ
- **ล็อกอิน/เชื่อมต่อ**:
  - เว้น Auth key ว่าง → รัน `tailscale up` เป็น background job แล้วแสดงลิงก์ `https://login.tailscale.com/a/...` ให้เปิดในเบราว์เซอร์เพื่อล็อกอิน (ระบบเชื่อมต่อให้อัตโนมัติ) — ยกเลิกได้ระหว่างรอ
  - ใส่ Auth key (`tskey-auth-...`) → รัน `tailscale up --authkey=...`; ตั้ง Hostname และเลือก `--ssh` / `--accept-routes` ได้
  - รหัส key ถูก redact ใน log/error และไม่เก็บยาวใน state ของ job
- **ตัดการเชื่อมต่อ (`down`) / ออกจาก Tailscale (`logout`)**: ต้องยืนยันในหน้าต่าง confirm (`confirm:true`) และจะยกเลิกงานล็อกอินที่ค้างอยู่ก่อน; `logout` ออกจาก tailnet แต่ state เครื่องใน `/var/lib/tailscale` ยังอยู่
- **สิทธิ์**: installer ตั้ง `tailscale set --operator=$TARGET_USER` ให้แล้ว จึงสั่งงานได้โดยไม่ต้อง sudo; ถ้า operator ยังไม่ถูกตั้ง ระบบจะลอง `sudo -n` แล้วจึงขอรหัส sudo ครั้งเดียว (คล้ายคอมโพเนนต์อื่น)
- **Uninstall** (แผง Components): ปิด/disable `tailscaled.service` และลบแพ็กเกจ `tailscale` — **ไม่ลบ** state `/var/lib/tailscale`
- API (ต้อง login cookie): `GET /api/tailscale/status`, `POST /api/tailscale/login` (`{authkey?, hostname?, ssh?, accept_routes?}` → `202` พร้อม `job`), `POST /api/tailscale/cancel`, `POST /api/tailscale/down`, `POST /api/tailscale/logout` (ทั้งสามตัวหลังต้องมี `{"confirm":true}`)

### โมเดล (Models)
- ค้นหา/กรอง loaded, LLM/Embedding
- **Load** — ตั้ง context (preset หรือพิมพ์เอง), GPU layers, flash attention, KV cache K/V, cache-reuse, CPU MoE layers, extra flags พร้อม **ประมาณการ VRAM/RAM สด** ก่อนโหลด
- **⚙ ตั้งค่า** — ค่าโหลด + Thinking/Sampling ต่อโมเดล
- **ลบโมเดล** — เฉพาะไฟล์ GGUF/.strata ปกติ ไม่แตะ symlink/blob/โมเดลที่โหลดอยู่
- **ไฟล์ `.strata` ที่ดาวน์โหลดไว้** แสดงเป็นแถวในตาราง Models หลัก (ค้นหา/กรอง/ลบได้) พร้อมป้ายระบุว่าโหลดผ่าน llama-swap ไม่ได้ — `/api/models` รวมข้อมูล registry กับ disk scan ใต้ `MODEL_ROOTS` เพื่อให้ไฟล์ที่สแกนรอบล่าสุดยังไม่ทันอัปเดตก็ยังมองเห็น
- ค่าโหลดถูกเก็บที่ `dashboard/state/model-configs/<model>.json` แล้ว resync ไป `/etc/llama-swap/config.yaml`

### แชท / Generate
- เลือกโมเดล, ตั้ง Thinking/System prompt/Temperature/Top P/Max tokens/Seed
- Enter = ส่ง, Shift+Enter = ขึ้นบรรทัดใหม่
- Telemetry สด: load time, prompt eval, TTFT, tok/s, tokens
- บันทึก usage ลงระบบเดียวกับ gateway
- Sidebar Playground ย่อ/ขยายได้ (จำสถานะใน `localStorage`) — เหมาะกับจอเล็กและมือถือ

### Strata (optional backend)
- ติดตั้ง/อัปเดตผ่าน `./install.sh --with-strata`, แผง Components (`strata update`) หรือสคริปต์ `scripts/03_ai_backends.sh`
- ตรวจพบ executable ที่ `~/.local/bin/strata` (หรือ `STRATA_BIN`) และดูเวอร์ชันจาก `strata --version`
- เลือก backend ต่อโมเดลได้ในหน้าตั้งค่าโมเดล: `llama-swap` (ค่าเริ่มต้น) หรือ `Strata` — ตัวเลือก Strata จะใช้ได้เฉพาะเมื่อติดตั้งแล้วและสถาปัตยกรรมของโมเดลรองรับ (`qwen4exp`, `qwen35moe`, `hy_v4_flash`, `inkling2`)
- Strata รันคนละพอร์ตจาก llama-swap โดยค่าเริ่มต้น `8080` และส่งคำสั่ง `~/.local/bin/strata serve --profile <run-config-หรือ-saved-profile> --port <port>` (ค้นหา executable เองแม้ PATH ของ service ไม่มี `~/.local/bin`) — กำหนดพอร์ตแยกต่อโมเดลได้และบันทึกใน `dashboard/state/model-configs/<model>.json`
- **Strata profile/run config**: `strata serve` ต้องได้รับ run config `strata-*.json` ที่ถูกต้อง (มี `exe`, `tokenizer`, `args` เป็นรายการข้อความ) หรือชื่อ saved profile (`~/.config/strata/profiles/<name>.json`, `schema_version: 1`, `id`, `source_config`, `overrides`) — Dashboard หา run config ให้อัตโนมัติจากโฟลเดอร์ติดตั้งที่ Strata ใช้ (`STRATA_INSTALL_DIR` / `STRATA_DATA_DIR` / ตำแหน่งจาก executable จริง / รายการที่จำไว้ใน `settings.json` หรือ `app-settings.json` / `$XDG_DATA_HOME/strata/install`) โดยจับคู่ `model_name`, ชื่อไฟล์ หรือ path ใน `args`
- **ระบุ profile เองได้** ผ่านช่อง `Strata profile (ไม่บังคับ)` ในหน้าตั้งค่าโมเดล (ส่ง/เก็บเป็นฟิลด์ `strata_profile`), env `STRATA_PROFILE` (ใช้ก่อนชื่อที่บันทึกใน model config) หรือ `STRATA_PROFILE_DIR` — รับทั้งชื่อ saved profile และ path ของ `strata-*.json`; ค่าที่ระบุจะถูกตรวจสอบก่อนแตะ process ใด ๆ และถ้าไม่พบ/ไม่ถูกต้อง/กำกวม (มีหลาย run config ตรงกัน) จะตอบ `409` พร้อมข้อความบอก path ที่ค้นหาและวิธีแก้ **โดยไม่หยุด Strata เดิม ไม่ unload llama-swap และไม่ spawn ใหม่** (Dashboard ไม่เดา `--profile <ชื่อโมเดล>.json` อีกต่อไป)
- Dashboard ดูแล process Strata ให้: `POST /api/load` ของโมเดล Strata จะตรวจ profile ก่อน แล้วจึง unload llama-swap, หยุด Strata เดิมถ้าสลับโมเดล/พอร์ต, เริ่ม Strata และรอ `/health`; ถ้าพอร์ตที่ตั้งไว้ถูกใช้อยู่จะเลือกพอร์ตว่างถัดไป (ข้ามพอร์ต dashboard/llama-swap) พร้อมแจ้งโน้ต เช่น `พอร์ต 39960 ถูกใช้อยู่ — ใช้พอร์ต 39961 แทน` — **ต้องมี run config จริงจาก Strata Setup/`strata launch`** (หรือสร้าง/ชี้ `strata_profile`) โมเดลจึงจะเริ่ม Strata ได้
- ถ้ามี Strata ภายนอกที่แข็งแรงรันโมเดลนั้นอยู่แล้ว (เช่นพอร์ตที่ตั้งใน config) จะใช้ตัวเดิมต่อโดยไม่ spawn/ไม่หยุด; `/api/unload` ของโมเดล Strata หยุดเฉพาะ Strata ที่ Dashboard เริ่มไว้ (ไม่แตะ llama-swap), `/api/unload-all` หยุด Strata ที่ดูแลพร้อม unload llama-swap, `GET /api/strata/status` ดูสถานะ และ `POST /api/strata/stop` หยุดเฉพาะ Strata ที่ Dashboard ดูแล (Strata ภายนอกไม่ถูกหยุด)
- แชทใน Dashboard (`POST /api/chat`) และ `POST /v1/chat/completions` ของ gateway จะ route ไป Strata ตาม backend ที่เลือกและเริ่ม Strata อัตโนมัติถ้ายังไม่รัน; การโหลดโมเดลผ่าน llama-swap จะหยุด Strata ที่ Dashboard ดูแลก่อน; เมื่อ Dashboard ปิดตัวจะหยุดเฉพาะ process Strata ลูกที่ดูแล (ไม่แตะ llama-swap หรือ Strata ภายนอก)
- `GET/POST /api/model-settings` รับ/คืนฟิลด์ `backend` (`llama-swap`|`strata`), `strata_port`, `strata_profile` (ไม่บังคับ) และ `backend_capabilities` (มี `strata_plan`/`strata_profile_resolved`/`strata_profile_error` ฯลฯ) — การเปลี่ยน backend/port/profile อย่างเดียวไม่ resync หรือรีสตาร์ต llama-swap; `POST /api/load` และ error ของ `/api/chat`, `/v1/chat/completions` คืนฟิลด์ profile (`profile_ok`, `profile_error`, `profile_source`, `profile_kind`, `profile_resolved_path`, `profiles_searched`) แบบอ่านง่ายโดยไม่คืน raw plan
- **สร้าง run config อัตโนมัติ (provisioning)**: เมื่อเลือก backend เป็น Strata โดยไม่มี `strata_profile`/`STRATA_PROFILE` และยังหา run config ไม่พบ ระบบจะค้นหาไฟล์ `.gguf`/`.strata` ในเครื่อง (โฟลเดอร์ `STRATA_MODELS_DIR`, `<STRATA_DATA_DIR>/models`, `$XDG_DATA_HOME/strata/models`, `~/.local/share/strata/models`, `MODELS_DIR` (ค่าเริ่มต้น `~/.local/share/arch-local-ai/models`), `~/models` รวมถึง path/link_path ใน registry และ basename/`dir_name` จากสูตรที่บันทึก; ข้าม `.strata` companion อย่าง MTP/Vision/Engram/mmproj) แล้วเรียก `<strata> scan <ไฟล์> --output json` (ลอง `--no-pictures --no-draft` ก่อน แล้ว fallback เป็น flag เดิมถ้า Strata เวอร์ชันเก่าปฏิเสธ) ตามเวลา timeout ที่กำหนด — รับเฉพาะ build ที่ `scan` ยืนยันว่า `ok: true`, ไม่มี `problems`, ไม่มีไฟล์ mismatch/`not_pinned`, ไม่ใช่ custom, family/model รองรับ, `can_start: true`, `missing` ไม่มีรายการที่จำเป็น (`optional: true` ที่ขาดได้ เช่น Vision/MTP/Loop แต่ install ถูกสั่งปิดทั้งหมด), ไฟล์ทุกชิ้นของ build อยู่ในโฟลเดอร์เดียวกันและมีไฟล์ candidate อยู่จริง; สำหรับ `qwen4-35b-a3b` ต้องมี `tokenizer.json` ที่ตรง pin ขนาด+SHA-256 ของ Strata (ไฟล์ tokenizer ที่ไม่ตรง pin จะไม่ถูก stage และไฟล์ที่ scan เป็น mismatch/not_pinned จะถูกปฏิเสธ)
- เมื่อผ่านเกณฑ์จะเตรียมโฟลเดอร์ staging แบบ symlink ใต้ `dashboard/state/strata-provision/` ให้ใช้ชื่อไฟล์ pinned ตามที่ Strata คาดหวัง (เช่น `Qwen4-35B-A3B-Balanced.strata`, `Qwen4-35B-A3B-PLE-Q4.gguf`, `tokenizer/`) โดยไม่คัดลอก/เปลี่ยนชื่อไฟล์ผู้ใช้ แล้วเรียกเฉพาะช่องทางติดตั้งของ Strata: `<strata> install --family <family> --model <model> --gguf-dir <staging> --yes --no-start --output jsonl --vision no --mtp off --loop off` (ไม่ตั้ง `STRATA_NO_ACQUIRE`; ใช้ env `STRATA_*`/`MODELS_DIR`/XDG เดิมของระบบ และไม่แก้ `STRATA_INSTALL_DIR` ให้ชี้โฟลเดอร์ว่าง) แล้วหา `run_config` ใหม่/เปลี่ยนแปลงที่ถูกต้องจาก JSONL หรือโฟลเดอร์ติดตั้ง — **ไม่ดาวน์โหลดหรือติดตั้งไฟล์ขนาดใหญ่แทนผู้ใช้** เพราะ `--gguf-dir` ทำให้ Strata ไม่ fetch ไฟล์ที่ขาด; ผลลัพธ์ conversion (`main/<build>`) และ staging จะอยู่ใน `dashboard/state/strata-provision/` (ลบโฟลเดอร์นี้ได้เมื่อไม่ใช้โมเดลแล้ว) ถ้าไฟล์ไม่รองรับ/ไม่พบไฟล์จะคืนสถานะ `unsupported`/`missing_files` พร้อมวิธีแก้ โดยไม่เรียก `install`
- หลังติดตั้งสำเร็จจะบันทึกสูตร `strata_provision` ลงใน model config (`dashboard/state/model-configs/<model>.json`) แบบ relative-only: `{"schema_version":1,"family":"...","model":"...","basename":"...gguf|.strata"}` และเพิ่ม `dir_name`/`run_config` (ชื่อไฟล์ `strata-*.json` เท่านั้น) เพื่อให้เครื่องใหม่/หลัง restart สร้าง run config ซ้ำได้; `_strata_resolve_profile` ใช้ชื่อ `run_config` จากสูตรค้นหาในโฟลเดอร์ติดตั้งต่อได้แม้ชื่อ run config ไม่ตรงกับ tag ของโมเดล
- `GET /api/model-settings` จะ auto-provision เฉพาะเมื่อมีสูตร `strata_provision` ที่ถูกต้องและยัง resolve profile ไม่ได้ (ถ้าไม่มีสูตรจะคืน `not_needed` โดยไม่ scan/install); `POST /api/model-settings`, `POST /api/load`, การเริ่ม Strata ผ่านแชท และ `GET/POST` ที่เลือก backend Strata จะ auto-provision เมื่อ profile ยัง resolve ไม่ได้ — ถ้า `strata_profile`/`STRATA_PROFILE` ถูกระบุไว้จะข้าม (`skipped`); ถ้ามี Strata ภายนอกที่แข็งแรงรันโมเดลนั้นอยู่แล้วจะใช้ต่อก่อนโดยไม่ provision/ spawn/หยุด
- ผล provisioning ถูกคืนเป็น `strata_provision` (คีย์คงที่ `ok`, `status`, `error`, `guidance`, `family`, `model`, `basename`, `source_basename`, `setup_ran`, `recipe_saved`, `profile`, `download_gb`) โดยไม่มี raw scan output หรือคีย์ `plan`; สถานะที่ใช้: `not_needed`, `skipped`, `ready`, `missing_files`, `unsupported`, `provisioned`, `error` — หน้าตั้งค่าโมเดลแสดงข้อความ/คำแนะนำใต้ช่อง profile และ toast เมื่อสร้าง run config สำเร็จ
- Dashboard ไม่โหลดโมเดลจริงระหว่างตรวจสถานะ/ติดตั้ง และไม่แตะ llama-swap เมื่อสลับ backend

### รูปภาพ (ComfyUI)
- เปิด/ปิด ComfyUI จากเว็บ, สร้าง SDXL/FLUX.3, gallery, img2img
- ดาวน์โหลด/อัปโหลดคอมโพเนนต์ (checkpoint/unet/text_encoder/vae/lora) จาก URL ได้
- ต้องมี `COMFYUI_CHECKPOINTS` ชี้โฟลเดอร์โมเดลของ ComfyUI
- **ตรวจ VRAM/RAM ก่อนสร้างรูป**: ประเมินจากไฟล์คอมโพเนนต์ที่เลือก (รวม lora และจำนวนรูป `n`) เทียบกับ VRAM/RAM จริง — ถ้า VRAM ไม่พอแต่มีโมเดลแชตโหลดอยู่จะตอบ `409 need_swap` (ส่ง `auto_unload=true` เพื่อสลับโหลดอัตโนมัติ) หรือ `507` ถ้าไม่พอจริง ๆ
- รูปเก็บเป็นไฟล์บนดิสก์ (`state/images/`) + index `state/images.json` (ไม่เก็บ Base64 ใน RAM) — เรียกดูผ่าน `GET /api/images/library` และ `/api/images/library/stats`

### ดาวน์โหลด (Downloads)
- ค้นหาโมเดล GGUF จาก Hugging Face พร้อมประเมินว่า fit กับ VRAM
- ดาวน์โหลด/หยุด/ทำต่อ, เก็บงานไว้ใน `state/hf-jobs.json`
- **รองรับ `.gguf` และ `.strata`** รวมถึง URL ของ Hugging Face ที่มี `/blob/` (แปลงเป็น `/resolve/` อัตโนมัติก่อนดาวน์โหลด) — งานดาวน์โหลดแสดง progress ต่อส่วนและ resume ได้
- **รองรับ GGUF แบบแบ่งส่วน (sharded)** เช่น `*-00001-of-00002.gguf`: เลือกไฟล์ส่วนใดส่วนหนึ่งแล้วจะค้นหาและดาวน์โหลดทุกส่วน (sibling) ลงโฟลเดอร์เดียวกัน, แสดงเป็นโมเดลเดียวพร้อมขนาดรวม/จำนวนส่วน, เตือนส่วนที่ขาด และบล็อกการโหลดจนกว่าจะครบ (ส่ง `-m` เฉพาะส่วน `*-00001-of-*.gguf` ให้ `llama-server`)
- **ตรวจพื้นที่ว่างก่อนดาวน์โหลด** (margin + ขนาดจริงจาก `Content-Length`/`Content-Range`), **resume ด้วย HTTP Range** เมื่อเน็ตหลุด, retry แบบ backoff และรายงาน `progress_pct` / `attempts` / `retries` / `resumed`

### PLE / MTP Companion Files
- ตรวจชื่อไฟล์ `*-PLE-*`, `*-ple*.gguf`, `*-MTP-*`, `*-mtp*.gguf` แล้วซ่อนจากรายการโมเดลหลัก
- จับคู่กับโมเดลตระกูลเดียวกันอัตโนมัติ; เลือก/เปิด-ปิดคู่ PLE/MTP ได้จากตัวควบคุมใต้ชื่อโมเดล (บันทึกใน `dashboard/state/model-configs/<model>.json` ฟิลด์ `aux`)
- ส่ง flag (`--ple-gguf` / `--mtp-*` เป็นต้น) เฉพาะที่ installed `llama-server --help` รองรับจริงเท่านั้น
- แผง **PLE / MTP Companion Files** ในหน้า Models ใช้จัดการและลบไฟล์ได้ (เช่นเดียวกับแผงไฟล์ `.strata`)

### API & Usage
- เปิด/ปิด gateway และการบังคับ API key
- สร้าง/ลบ/หมุน/เปลี่ยนชื่อ API key (scope `chat` / `full`), คัดลอกได้ตลอด — การเปลี่ยนชื่อไม่เปลี่ยน id/hash/prefix/token คีย์เดิมจึงยังใช้งานได้
- Export / Import Quick Presets เป็นไฟล์ JSON (แชร์ต่อได้; import เป็นการ merge ไม่ทับ id เดิม)
- Usage: tokens, TTFT, gen tok/s (ถ่วงน้ำหนักจาก `timings` จริง), แยกตามโมเดล/คีย์, กราฟ 30 วัน
- **ตัวกรองตาม key ทำงานฝั่ง server** (`?key=...`) ไม่ใช่กรองแถวฝั่ง client
- internal load/health probe ถูกบันทึกเป็น `internal: true` แต่ไม่นับในสถิติ

### Log
- log แยกหมวดบนดิสก์: `system`, `service`, `model`, `api`, `error` (ERROR ถูก mirror ไป `error.log`) พร้อมหมุนไฟล์ตามขนาด/อายุ (`DASHBOARD_LOG_*`)
- ดูย้อนหลังผ่าน `GET /api/logs/stream?category=...&lines=...&level=...&q=...` หรือ `/api/logs/categories`; แท็บ Log เดิมยังดู log ของ llama-swap ได้

### Terminal
- PTY/WebSocket เป็น shell ของ user จริง เปิดได้สูงสุด 3 tab (ต้อง login แล้วเท่านั้น)

### ตั้งค่า (Settings)
- ความปลอดภัย: เปลี่ยนรหัส, เปิด/ปิด 2FA, ดู otpauth URI
- Rescan/Resync โมเดล, Restart llama-swap
- **Restart Dashboard** (`POST /api/system/restart-dashboard`, ปุ่มในแท็บ Settings) — ตั้งเวลารีสตาร์ตแบบ background หลัง 1 วินาที, มี checkbox restart Dashboard หลัง update/rollback (ค่าเริ่มต้นเปิด) และหน้าเว็บ poll `/api/auth/status` เพื่อรอ PID ใหม่แล้วโหลดใหม่เอง
- **Power**: Reboot / Shutdown — ต้องพิมพ์ `REBOOT` หรือ `SHUTDOWN` ให้ตรง + ติ๊กยืนยัน แล้วยืนยันซ้ำใน **confirmation modal** (กล่องยืนยันกลางจอ) อีกครั้ง
- ตั้งค่า idle auto-unload, backup/restore (ไม่รวม secrets)
- **Config Backup / Restore (.zip)**: รวม presets, ชื่อ API key (ไม่มี hash/token), per-model configs, idle/benchmarks และ gateway switches ในไฟล์ `.zip` เดียว; restore คืนชื่อคีย์ให้คีย์เดิมที่ id ตรงกันโดยไม่แตะ hash/token/scope
- **Disk & Cache**: แสดงพื้นที่ดิสก์รวม + breakdown และปุ่มเคลียร์เฉพาะ `__pycache__`, ไฟล์ `.part` ที่ค้าง (ยกเว้นงานดาวน์โหลดที่ยัง active/paused) และไฟล์ `.tmp` เก่าใน state (ค่าเริ่มต้นเก่า 60 นาที ปรับได้ด้วย `DASHBOARD_CACHE_STALE_MINUTES`) — ไม่แตะโมเดล รูปภาพ presets หรือ API keys
- **Health monitor**: ตรวจ `/health` ของ llama-swap ทุก 30 วิ (timeout จับกรณีค้าง), แจ้งเตือนใน log `service`/`error` และ auto-restart เมื่อล้มติดกันครบ threshold
- **Update / Rollback / Reset / Delete AI**: อัปเดตจาก git พร้อม backup tag + snapshot ก่อนเสมอ; rollback ย้อนกลับได้; reset คืนค่า preset/idle/benchmark/model config เป็นค่าเริ่มต้น; ลบ AI stack ต้องยืนยันรหัส/ข้อความและ challenge token (ดูข้อ 10.1)

### ธีม
- **Minimal** (ค่าเริ่มต้น): เทาถ่าน เส้นบาง เงาน้อย ตัวเลข monospace
- **Classic**: dark teal แบบ bento เดิม

ธีมทั้งสองใช้ markup/ID ชุดเดียวกัน — สลับได้ทันทีจากเมนูมุมขวาบน และจำค่าใน `localStorage` (`arch-local-ai.theme`) มีผลกับหน้า login/setup ด้วย

### ภาษา (ไทย / อังกฤษ)
- ปุ่ม `TH`/`EN` บนแถบบน (และหน้า Login) สลับภาษาทันที จำค่าใน `localStorage` (`arch-local-ai.lang`)
- **แปลครบทุกหน้า/ทุกแท็บ** รวมข้อความที่ render ภายหลัง (ตาราง, toast, modal, สถานะสด) ผ่าน `dashboard/static/i18n.js` + `MutationObserver` — ต้นฉบับไทยถูกจำไว้ (WeakMap) สลับกลับไทยได้ตรงตามเดิม
- หน้า Login มีตัวแปลของตัวเอง (โหลดแยก ไม่พึ่ง i18n.js)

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

### 10.1 API ระบบ/แบ็กเอนด์ที่เพิ่ม (ต้อง login ด้วย cookie ยกเว้น MCP token)

```bash
# ---- Logs แยกหมวด ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/logs/categories'
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/logs/stream?category=error&lines=100&level=ERROR&q=health'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/logs/prune -H 'Content-Type: application/json' -d '{}'

# ---- Power (SQLite, ไม่เก็บประวัติใน RAM) ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/power/summary?period=day'   # now|hour|day|week|month|year
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/power/samples?seconds=3600&limit=50'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/power/sample -H 'Content-Type: application/json' -d '{}'

# ---- System update / rollback (ต้อง confirm + phrase + backup อัตโนมัติ) ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/system/update/status?fetch=1'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/update -H 'Content-Type: application/json' \
  -d '{"confirm":true,"phrase":"UPDATE","restart":true}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/rollback -H 'Content-Type: application/json' \
  -d '{"confirm":true,"phrase":"ROLLBACK","target":"backup-before-update-<ts>","restart":true}'

# ---- Reset AI defaults (สองขั้นตอน: confirm -> challenge -> reset) ----
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/reset/confirm -H 'Content-Type: application/json' -d '{}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/reset -H 'Content-Type: application/json' \
  -d '{"confirm":true,"phrase":"RESET AI","challenge":"<token>"}'

# ---- ลบ AI stack ออกจากเครื่อง (สองขั้นตอน + challenge, รันแบบ async) ----
curl -s -b cookie.txt http://127.0.0.1:3001/api/system/delete-ai/plan
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/delete-ai/confirm -H 'Content-Type: application/json' -d '{}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/system/delete-ai -H 'Content-Type: application/json' \
  -d '{"confirm":true,"phrase":"DELETE AI","challenge":"<token>","flags":["--keep-dashboard"]}'
# flags ที่อนุญาต: --purge-models --purge-repo --keep-dashboard --purge-comfyui
# script จริง: sudo bash scripts/uninstall_ai_stack.sh --yes   (ติดตั้งเป็น /usr/local/bin/ai-stack-uninstall)

# ---- Health monitor ----
curl -s -b cookie.txt http://127.0.0.1:3001/api/health/status
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/health/check -H 'Content-Type: application/json' -d '{}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/health/config -H 'Content-Type: application/json' \
  -d '{"auto_restart":true,"fail_threshold":3,"interval_sec":30}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/health/restart -H 'Content-Type: application/json' -d '{}'

# ---- รูปภาพ: memory guard + library ----
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/images/generate -H 'Content-Type: application/json' \
  -d '{"arch":"sdxl","model":"model.safetensors","prompt":"a cat","width":1024,"height":1024,"auto_unload":true}'
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/images/library?limit=24&offset=0&q=cat&model=model.safetensors'
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/images/library/stats'

# ---- Add-ons: rename API key ----
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/keys/rename -H 'Content-Type: application/json' \
  -d '{"id":"key_...","name":"new name"}'

# ---- Add-ons: presets export / import JSON (merge, ไม่ทับ id เดิม) ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/presets/export' -o presets.json
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/presets/import \
  -H 'Content-Type: application/json' --data-binary @presets.json

# ---- Add-ons: config backup / restore .zip (ไม่มี hash/token) ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/config/backup' -o config.zip
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/config/restore \
  -H 'Content-Type: application/zip' --data-binary @config.zip

# ---- Add-ons: disk overview + clear cache/temp ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/disk/overview'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/disk/clear-cache \
  -H 'Content-Type: application/json' -d '{}'

# ---- Add-ons: components status / install / update ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/components/status'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/components/install \
  -H 'Content-Type: application/json' -d '{"component":"strata","confirm":true,"dry_run":true}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/components/update \
  -H 'Content-Type: application/json' -d '{"component":"strata","confirm":true,"dry_run":false}'

# ---- Add-ons: Tailscale (status / login job / cancel / down / logout) ----
curl -s -b cookie.txt 'http://127.0.0.1:3001/api/tailscale/status'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/tailscale/login \
  -H 'Content-Type: application/json' -d '{"hostname":"ai-box","ssh":true,"accept_routes":true}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/tailscale/cancel -H 'Content-Type: application/json' -d '{}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/tailscale/down -H 'Content-Type: application/json' -d '{"confirm":true}'
curl -s -b cookie.txt -X POST http://127.0.0.1:3001/api/tailscale/logout -H 'Content-Type: application/json' -d '{"confirm":true}'
```

### 10.2 MCP server (read-only, stdio)

- ไฟล์ `dashboard/mcp_server.py` (stdlib ล้วน) คุยกับ HTTP API เดิมด้วย token แยก (`X-MCP-Token`)
- token อยู่ที่ `<state>/mcp-token` (`0600`, สร้างอัตโนมัติเมื่อ start) หรือกำหนดผ่าน `MCP_TOKEN`
- รับ token **เฉพาะจาก localhost และ Tailscale** (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) และ **เฉพาะ GET ที่อยู่ใน whitelist อ่านอย่างเดียว**:
  `/api/status`, `/api/models`, `/api/power/summary`, `/api/power/samples`, `/api/health/status`, `/api/settings/system`, `/api/logs/stream`, `/api/logs/categories`
- endpoint อื่น (รวมทุก POST/update/reset/delete) ยังต้องใช้ session cookie ของ browser เหมือนเดิม — token นี้เขียนอะไรไม่ได้
- tools: `get_system_stats`, `get_power_usage`, `get_service_status`, `get_recent_logs`, `list_models`

```bash
# ทดสอบ token ตรง ๆ (เครื่องเดียวกัน)
curl -s http://127.0.0.1:3001/api/power/summary?period=day \
  -H "X-MCP-Token: $(cat dashboard/state/mcp-token)"

# รัน MCP server (stdio JSON-RPC 2.0) — ตั้งค่าใน MCP client
MCP_DASHBOARD_URL=http://127.0.0.1:3001 \
MCP_TOKEN_FILE=dashboard/state/mcp-token \
python3 dashboard/mcp_server.py
```

ตัวอย่าง config ของ MCP client (stdio):

```json
{
  "mcpServers": {
    "arch-ai-dashboard": {
      "command": "python3",
      "args": ["<repo>/dashboard/mcp_server.py"],
      "env": {
        "MCP_DASHBOARD_URL": "http://127.0.0.1:3001",
        "MCP_TOKEN_FILE": "<repo>/dashboard/state/mcp-token"
      }
    }
  }
}
```

---

## 11. Open WebUI & component add-ons

- container `open-webui` พอร์ต 3000, `restart=unless-stopped`
- ถ้า container หยุดอยู่ แดชบอร์ดจะแสดงสถานะ `Open WebUI: stopped` แบบอ่านง่าย (ไม่โชว์ Docker stderr ดิบ) พร้อมปุ่ม **Start Open WebUI** / **Restart Open WebUI** — endpoint `POST /api/service/start-openwebui` และ `POST /api/service/restart-openwebui`
- คอมโพเนนต์เสริมทั้งหมด (Ollama, Open WebUI, ComfyUI, OpenRGB, Strata, Tailscale) ตรวจสถานะรวมที่ `GET /api/components/status` และติดตั้ง/อัปเดต/ถอนผ่าน `POST /api/components/install`, `POST /api/components/update`, `POST /api/components/uninstall` (รองรับ `dry_run`) โดยไม่บังคับติดตั้งเป็นค่าเริ่มต้น
- Tailscale มี endpoint เพิ่มเติมสำหรับล็อกอิน/ตัดการเชื่อมต่อ: `GET /api/tailscale/status`, `POST /api/tailscale/login`, `POST /api/tailscale/cancel`, `POST /api/tailscale/down`, `POST /api/tailscale/logout` (ดูข้อ 9 — Tailscale)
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
systemctl --user restart arch-ai-dashboard.service
systemctl --user status arch-ai-dashboard.service --no-pager -l
journalctl --user -u arch-ai-dashboard.service -n 50 --no-pager

# เขียน unit ใหม่จาก repo แล้ว reload (stage 05 ทำให้นี้อยู่แล้ว)
cp arch-ai-dashboard.service ~/.config/systemd/user/arch-ai-dashboard.service
systemctl --user daemon-reload
systemctl --user enable --now arch-ai-dashboard.service
systemctl --user status arch-ai-dashboard.service --no-pager -l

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
systemctl --user restart arch-ai-dashboard.service

# เช็คทั้งหมด
./status.sh
```

รีบูตเครื่อง (headless — ทุก service กลับมาเอง ยกเว้น ComfyUI):

```bash
sudo reboot
```

หรือจาก Dashboard → ตั้งค่า → Power → รีบูตเครื่อง (พิมพ์ `REBOOT` + ติ๊กยืนยัน + ยืนยันใน modal)

ปิดเครื่องจาก Dashboard → ตั้งค่า → Power → ปิดเครื่อง (พิมพ์ `SHUTDOWN` + ติ๊กยืนยัน + ยืนยันใน modal)

### เช็กลิสต์หลังรีสตาร์ท

- [ ] `systemctl --user is-active arch-ai-dashboard.service` → `active`
- [ ] เปิด `:3001` แล้ว login + 2FA ผ่าน
- [ ] `curl -s http://127.0.0.1:1234/v1/models` เห็นโมเดลครบ
- [ ] Open WebUI ชื่อโมเดลไม่มี `/` แปลกปลอม
- [ ] usage/presets/ค่าโหลดเดิมไม่หาย (อยู่ใน `dashboard/state/`)

---

## 13. แก้ปัญหาเบื้องต้น

**เปิด Dashboard ไม่ได้ / หน้าขาว**

```bash
systemctl --user status arch-ai-dashboard.service --no-pager -l | head -20
journalctl --user -u arch-ai-dashboard.service -n 80 --no-pager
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
sudo bash "$PWD/install-llama-swap-root.sh"
systemctl --user restart arch-ai-dashboard.service
```

**Extra flags มีอักขระคล้ายจุด (`•`) แล้วไม่ถูกแปลง**

- ตัวสแกนใน `/usr/local/bin` เก่า → รัน `install-llama-swap-root.sh` ซ้ำ (idempotent) แล้ว resync

**ปุ่ม Reboot / Shutdown ขึ้นว่าไม่มีสิทธิ์**

- ต้องมี NOPASSWD สำหรับ `/usr/bin/systemctl reboot` และ `/usr/bin/systemctl poweroff` ใน `/etc/sudoers.d/arch-ai-dashboard`
- `shutdown` ใช้ endpoint `POST /api/system/shutdown` (body `{"confirm":true,"phrase":"SHUTDOWN"}`) — ถ้าไม่มีสิทธิ์จะตอบ `403` พร้อมคำแนะนำ ไม่สั่งปิดเครื่อง

- ตรวจ `/etc/sudoers.d/arch-ai-dashboard` (ติดตั้งโดย stage 05 หรือ `install-llama-swap-root.sh`)
- **อย่าทดสอบด้วย `sudo -n /usr/bin/systemctl reboot`** เพราะรีบูตจริง — ใช้ `sudo -n -l` ดูสิทธิ์แทน

**ComfyUI ไม่ขึ้น**

```bash
systemctl --user status comfyui.service --no-pager -l | head -20
journalctl --user -u comfyui.service -n 120 --no-pager
curl -s http://127.0.0.1:8188/system_stats | head -c 200; echo
```

**stage 04 ขึ้น `sshd: no hostkeys available -- exiting`**

เครื่อง Arch ที่เพิ่งติดตั้งยังไม่มี SSH host keys ทำให้ `sshd -t` fail — installer รุ่นใหม่รัน `ssh-keygen -A` ให้อัตโนมัติแล้ว (ข้ามใน `--dry-run`) ถ้าเจอ error นี้จากรุ่นเก่าหรือรัน stage ด้วยมือ:

```bash
sudo ssh-keygen -A
sudo sshd -t
sudo systemctl enable --now sshd
```

**รีบูตแล้ว GPU ขึ้น `n/a` / `nvidia-smi` ต่อไดรเวอร์ไม่ได้**

`dkms status` มักค้างเป็น `nvidia/<version>: added` (ยังไม่ build/install ให้ kernel ปัจจุบัน) — stage 02 รุ่นใหม่ตรวจและสั่ง build/install ให้อัตโนมัติก่อน `mkinitcpio -P` แล้ว ถ้ายังเจอจากรุ่นเก่าหรือรันด้วยมือ:

```bash
dkms status
sudo dkms install nvidia/<version> -k "$(uname -r)"   # หรือ sudo dkms autoinstall -k "$(uname -r)"
sudo mkinitcpio -P
sudo modprobe nvidia
nvidia-smi
```

**รีบูตแล้ว SSH/Tailscale ไม่ต่อ**

```bash
systemctl status sshd tailscaled --no-pager | head -30
sudo systemctl enable --now tailscaled   # Tailscale เป็น optional — ต้องติดตั้งด้วย ./install.sh --with-tailscale ก่อน
sudo systemctl restart tailscaled
tailscale status
# ต่อจอ/คีย์บอร์ดที่ console (TTY) ได้เสมอ — desktop ไม่ได้ถูกลบ
```

**แท็บ Tailscale ขึ้นต้องขอรหัส sudo / สั่งงานไม่ได้**

```bash
sudo tailscale set --operator="$USER"   # ให้ Dashboard สั่ง tailscale ได้โดยไม่ต้อง sudo
systemctl status tailscaled --no-pager | head -20
```

- ถ้ายังไม่ได้ติดตั้ง: กดปุ่มติดตั้งในแท็บ Tailscale หรือรัน `./install.sh --with-tailscale`
- ถ้า `tailscale up` ค้างรอเบราว์เซอร์: เปิดลิงก์ที่แสดงในแท็บหรือกด **ยกเลิกการล็อกอิน** (timeout ตั้งได้ที่ `DASHBOARD_TAILSCALE_LOGIN_TIMEOUT_SEC`)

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
- **Sudoers แบบจำกัด** (ไม่ให้ sudo ทั้งหมด) + polkit เฉพาะ reboot/power-off; `ai-stack-uninstall` เป็น helper เดียวที่ลบ stack และตรวจสิทธิ์ root/ยืนยันก่อนทำงาน
- **คำสั่งระบบผ่าน whitelist**: ไม่มี command injection — path/ref ถูก validate, uninstall flags ถูก allowlist, TLS/ซิงก์ใช้ argument array
- **MCP token แยกจาก login**: สร้าง `state/mcp-token` (`0600`) ใช้ได้เฉพาะ GET whitelist จาก localhost/Tailscale และไม่ bypass session ของ browser
- **ข้อมูลหนักอยู่บนดิสก์**: log แยกไฟล์, power อยู่ใน SQLite (`state/power.db`), รูปภาพเป็นไฟล์ใน `state/images/` — ไม่เก็บ Base64/ประวัติยาวใน RAM
- **Update/Reset/Delete คุ้มครองด้วยการยืนยันซ้ำ**: `UPDATE` / `ROLLBACK` / `RESET AI` / `DELETE AI` + `confirm:true` (+ challenge token สำหรับ reset/delete) และ backup tag/snapshot ก่อนแก้ไขเสมอ; ตัวติดตั้งปล่อย Open WebUI/ComfyUI เป็น optional
- **llama-swap ไม่มี auth** — ใช้เฉพาะ LAN/Tailscale
- **Backup JSON** ที่ export จากเว็บไม่มี secrets (`secrets_included: false`)
- **Tailscale login job**: Auth key ถูก redact ใน log/output และไม่เก็บใน job state; `down`/`logout` ต้องส่ง `confirm:true` และยกเลิก job ที่ค้างก่อน — ตัวเลือก Tailscale ยังปิดเป็นค่าเริ่มต้น

---

## 15. ไฟล์และโฟลเดอร์

```
arch-ai-server-dashboard/
├── install.sh                    # ตัวติดตั้งหลัก (sudo ครั้งเดียว, --dry-run/--mock-gpu)
├── scripts/
│   ├── lib.sh                    # helper ร่วม (log, run, env_set, GPU detect, pacman/AUR)
│   ├── 01_preflight.sh           # audit ฮาร์ดแวร์/OS/บริการ
│   ├── 02_system_deps.sh         # แพ็กเกจ + ไดรเวอร์ + docker
│   ├── 03_ai_backends.sh         # llama.cpp + llama-swap + optional components (รวม Tailscale)
│   ├── 04_network_headless.sh    # sshd + (ถ้าเปิด) tailscale + ปิด DM
│   ├── 05_dashboard_setup.sh     # .env/secrets + service + sudoers/polkit
│   ├── setup_mock_gpu.sh         # nvidia-smi ปลอมสำหรับ VM
│   ├── reset_2fa.sh              # รีเซ็ตรหัส/ล้าง 2FA
│   └── uninstall_ai_stack.sh     # ลบ AI stack (ติดตั้งเป็น /usr/local/bin/ai-stack-uninstall)
├── dashboard/
│   ├── server.py                 # backend ทั้งหมด (stdlib ล้วน)
│   ├── backend_core.py           # core services แยกส่วน (logs/power/downloads/health/systemops/library)
│   ├── mcp_server.py             # MCP read-only stdio server (ใช้ HTTP API + X-MCP-Token)
│   ├── .env.example              # เทมเพลตค่า environment (commit ได้)
│   ├── .env                      # ค่าจริง + secrets (0600, ห้าม commit)
│   ├── state/                    # admin.json, totp.json, session-secret, api-keys.json,
│   │                             # usage.jsonl, presets.json, model-configs/, images/,
│   │                             # power.db, mcp-token (0600), health.json, updates.json, backups/
│   ├── logs/                     # (ถ้าตั้ง DASHBOARD_LOG_DIR) log แยกหมวด + ไฟล์หมุน
│   └── static/                   # index.html, login.html, setup.html, app.js, style.css
├── install-llama-swap-root.sh    # ติดตั้ง llama-swap system service + sudoers (ต้อง sudo)
├── install-root.sh / revert-root.sh   # ตั้ง/ย้อน boot target (legacy, installer ทำแทนแล้ว)
├── llama-swap-scan.py            # สแกน GGUF → config/registry (ติดตั้งเป็น /usr/local/bin/llama-swap-scan)
├── llama-swap-sync.sh            # scan + refresh + restart (ติดตั้งเป็น /usr/local/bin/llama-swap-sync)
├── llama-swap-config.yaml        # staging config (ก่อนติดตั้ง system service)
├── llama-swap-models.json        # staging registry
├── arch-ai-dashboard.service     # user unit ของ Dashboard
├── comfyui.service               # user unit ของ ComfyUI
├── status.sh                     # สรุปสถานะทั้ง stack
├── .gitignore                    # กัน secrets/โมเดล/logs ขึ้น git
└── logs/ , backups/              # ไม่ commit
```

ไฟล์ที่ตัวติดตั้งสร้างนอก repo:
`/usr/local/bin/{llama-swap,llama-swap-scan,llama-swap-sync,llama-server,ai-stack-uninstall}`,
`/etc/llama-swap/{config.yaml,models.json,install-path,models-root,runtime,lib-path}`,
`/etc/ld.so.conf.d/arch-ai-llama.conf` (auto-detected `libllama*.so*` directory for ldconfig),
`/etc/systemd/system/llama-swap.service`,
`/etc/sudoers.d/arch-ai-dashboard`,
`/etc/polkit-1/rules.d/50-arch-ai-dashboard.rules`,
`/etc/modules-load.d/i2c.conf` (i2c-dev + i2c-i801 สำหรับ OpenRGB),
`~/.config/systemd/user/arch-ai-dashboard.service`

ไม่มีไฟล์โมเดลหรือข้อมูลผู้ใช้เดิมถูกลบ — การติดตั้งเขียนทับเฉพาะไฟล์ที่สคริปต์สร้างเอง
(และ Open WebUI / ComfyUI / OpenRGB / Strata / Tailscale จะถูกติดตั้ง/เปิดใช้เฉพาะเมื่อสั่ง `--with-openwebui` / `--with-comfyui` / `--with-openrgb` / `--with-strata` / `--with-tailscale`)

### Unit ของ Dashboard

- unit ชื่อ `arch-ai-dashboard.service` (ไฟล์ `arch-ai-dashboard.service` ใน repo)
- `scripts/05_dashboard_setup.sh` เขียน unit ใหม่และ `enable --now` ให้อัตโนมัติ (โหมด `DRY_RUN=1` แสดงแผนโดยไม่แก้ไฟล์/ไม่แตะ systemd)
- unit เก่าของเครื่องเดิมถูกล้างโดย `scripts/uninstall_ai_stack.sh`
- ตรวจสถานะและ log: `systemctl --user status arch-ai-dashboard.service` / `journalctl --user -u arch-ai-dashboard.service`

---

## AI-Assisted Development & Credits

โปรเจกต์นี้เป็นงาน Experimental/ส่วนตัวที่พัฒนาแบบ **AI-assisted** โดยมี **NiNE99410** เป็นผู้ดูแล กำหนดทิศทาง ทดสอบ และตรวจสอบผลลัพธ์

- **Maintainer / Author**: NiNE99410 (`https://github.com/NiNE99410`)
- **AI-assisted contributions**: DeepSeek V4.1 Flash, Muse Ember 1.1, SubQ Savant 1.4, Gemini 4 Hydrogen
- โค้ด เอกสาร และสคริปต์บางส่วนถูกสร้าง/ปรับปรุงด้วยเครื่องมือ AI ภายใต้การรีวิวของผู้ดูแล — โปรดตรวจสอบความเหมาะสมกับระบบของคุณและสำรองข้อมูลก่อนใช้งานจริง

---

*แก้ `server.py` แล้วอย่าลืม: `systemctl --user restart arch-ai-dashboard.service`*
