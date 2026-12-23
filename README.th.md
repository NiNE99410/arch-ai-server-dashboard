[English](README.md) | [ภาษาไทย](README.th.md)

# arch-ai-server-dashboard

แดชบอร์ดสำหรับคุม Local AI บนเครื่อง Arch Linux headless
ใช้ llama-swap กับ llama.cpp รันโมเดล GGUF และเลือกใช้ Strata ได้

ทดสอบบน Arch Linux (headless) + RTX 3060 12GB

![หน้าภาพรวม](docs/screenshots/overview.png)
![หน้าโมเดล](docs/screenshots/models.png)
![หน้าดาวน์โหลด](docs/screenshots/downloads.png)

## ติดตั้ง

ต้องมี Arch Linux, user ในกลุ่ม `wheel` และพื้นที่ว่างประมาณ 20 GB (ไม่รวมโมเดล)

```bash
curl -fsSL https://raw.githubusercontent.com/NiNE99410/arch-ai-server-dashboard/main/bootstrap.sh | bash
```

สคริปต์ bootstrap จะติดตั้ง `git` ให้ถ้ายังไม่มี, clone repo ไปที่ `~/arch-ai-server-dashboard` (หรืออัปเดตโฟลเดอร์เดิมด้วย `git pull --ff-only`) แล้วรัน `./install.sh` ให้อัตโนมัติ

<details>
<summary>ทางเลือก: ติดตั้งเองด้วย git clone</summary>

```bash
sudo pacman -S --needed --noconfirm git
git clone https://github.com/NiNE99410/arch-ai-server-dashboard.git ~/arch-ai-server-dashboard
cd ~/arch-ai-server-dashboard
./install.sh
```

</details>

เสร็จแล้วเปิด `http://<IP>:3001/setup` เพื่อสร้างบัญชี admin
ไฟล์โมเดลวางไว้ที่ `~/.local/share/arch-local-ai/models`

ตัวติดตั้งจะตั้งให้เครื่องบูตแบบไม่มี desktop ถ้าจะกลับไปใช้ desktop:
`sudo systemctl set-default graphical.target`

## บริการ

| บริการ | พอร์ต | |
|---|---|---|
| Dashboard | 3001 | หน้าเว็บหลัก |
| llama-swap | 1234 | API แบบ OpenAI |
| Open WebUI | 3000 | หน้าแชท (เสริม) |
| ComfyUI | 8188 | สร้างรูป (เสริม) |
| Strata | 8080 | backend ทางเลือก (เสริม) |

Tailscale กับ OpenRGB ก็เลือกติดตั้งได้

ในแดชบอร์ดโหลด/unload โมเดล, แชท, ดู GPU/RAM/CPU, ดาวน์โหลดจาก Hugging Face, จัดการ API key, ดู log, เปิด terminal และสั่งรีบูต/ปิดเครื่องได้

## หมายเหตุ

โปรเจกต์ทดลอง ยังแก้อยู่เรื่อย ๆ

ใช้ใน LAN ที่ไว้ใจได้หรือผ่าน Tailscale เท่านั้น อย่า port-forward
พอร์ต 1234 ไม่มีการยืนยันตัวตน และแดชบอร์ดมี terminal ที่เข้าถึงเครื่องได้จริง
