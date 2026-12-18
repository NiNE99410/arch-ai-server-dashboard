/* ============================================================================
   Full Thai -> English translation for the dashboard UI.

   The dashboard is written in Thai. This file keeps a phrase table and swaps
   every rendered Thai text node / attribute to English when the language is
   set to "en". Originals are remembered in a WeakMap so switching back to Thai
   restores the exact source text, and a MutationObserver covers content that is
   rendered later (tables, toasts, modals, live status).

   Loaded before app.js. app.js calls LMI18N.init() from bind().
   ========================================================================== */
(function () {
  "use strict";

  var STORAGE_KEY = "lmstudio.lang";
  var THAI = /[\u0E00-\u0E7F]/;
  var ATTRS = ["placeholder", "title", "aria-label", "alt"];

  /* ------------------------------------------------------------------------
     Exact phrases. Key = whitespace-normalised Thai text.
     ---------------------------------------------------------------------- */
  var EXACT = {
    /* --- shell / navigation --- */
    "ภาพรวม": "Overview",
    "โมเดล": "Models",
    "แชท / Generate": "Chat / Generate",
    "รูปภาพ": "Images",
    "ดาวน์โหลด": "Downloads",
    "API & การใช้": "API & Usage",
    "ตั้งค่า": "Settings",
    "ธีม · Theme": "Theme",
    "สะอาด มินิมอล พรีเมียม": "Clean premium minimal",
    "Dark teal bento เดิม": "Original dark-teal bento",
    "ออกจากระบบ": "Sign out",
    "ปิด Tab": "Close tab",
    "ปิด tab นี้": "Close this tab",
    "Language / ภาษา": "Language",
    "Theme / เปลี่ยนธีม": "Change theme",
    "เปลี่ยนธีม": "Change theme",

    /* --- overview --- */
    "กดปุ่มเดียว — llama-swap โหลดโมเดลและตั้ง Temperature ให้อัตโนมัติ (โหลดทีละโมเดล คืน VRAM เมื่อสลับ)":
      "One click — llama-swap loads the model and sets Temperature automatically (one model at a time, VRAM is released on switch)",
    "จัดการ presets": "Manage presets",
    "คืน VRAM ทั้งหมด": "Free all VRAM",
    "ไปที่แชท": "Go to chat",
    "เลือกโมเดล": "Select model",
    "ดาวน์โหลดโมเดล": "Download models",
    "สร้างรูปภาพ": "Generate images",
    "พร้อมใช้งาน": "Ready",
    "auto (request แรก)": "auto (first request)",
    "คืน VRAM": "Free VRAM",
    "จัดการ API": "Manage API",
    "ComfyUI ไม่ตอบสนอง — กด Start ComfyUI หรือตรวจสอบ service":
      "ComfyUI is not responding — press Start ComfyUI or check the service",
    "ไปที่รูปภาพ": "Go to images",
    "ทั้งหมด": "All",
    "llama-swap โหลดโมเดลอัตโนมัติเมื่อมี request แรก (หนึ่งโมเดลต่อครั้ง) • ปุ่ม Load ตั้งค่า context/GPU layers/flash/KV cache/ประมาณการ VRAM ได้ทันที • ปุ่มตั้งค่า (sliders) ตั้งค่าทุกอย่างต่อโมเดลทั้งการโหลด (context/flags) และ Thinking/Sampling (มีผลกับแชทในแดชบอร์ด) • ลบได้เฉพาะไฟล์ GGUF ปกติ ไม่ลบ symlink/Ollama blob":
      "llama-swap loads a model automatically on the first request (one model at a time) • Load configures context/GPU layers/flash/KV cache and estimates VRAM • the sliders button configures everything per model, both loading (context/flags) and Thinking/Sampling (applies to dashboard chat) • only plain GGUF files can be deleted — symlinks/Ollama blobs are never touched",
    "ตั้งค่าโมเดลนี้": "Configure this model",
    "auto (ตามโมเดล)": "auto (per model)",
    "Sampling ละเอียด": "Detailed sampling",
    "llama-swap · โหลดทีละโมเดลและคืน VRAM อัตโนมัติ":
      "llama-swap · loads one model at a time and frees VRAM automatically",
    "วันนี้อยากให้ช่วยอะไรดี?": "What can I help you with today?",
    "อธิบายเรื่องโมเดล": "Explain a model",
    "Quantization ต่างกันอย่างไร": "How do quantizations differ",
    "เขียนโค้ด": "Write code",
    "Python อ่าน JSONL + สรุปสถิติ": "Python reads JSONL + summary stats",
    "ปรับข้อความ": "Rewrite text",
    "ทำให้สุภาพและกระชับ": "Make it polite and concise",
    "วางแผนงาน": "Plan a task",
    "ตาราง 1 สัปดาห์แบบมีเวลา": "One-week schedule with times",
    "ส่ง": "Send",
    "ส่งข้อความ (Enter)": "Send message (Enter)",
    "1 ผล": "1 result",

    /* --- images --- */
    "ซิงก์กับ Open WebUI": "Sync with Open WebUI",
    "ใช้ ComfyUI ในเครื่อง. โมเดลภาพทั้งหมดจะแสดงใน Open WebUI ด้วย (หลังกดซิงก์) — เลือกได้ทั้ง realistic / anime / NSFW":
      "Uses local ComfyUI. All image models also appear in Open WebUI (after syncing) — realistic / anime / NSFW are all selectable",
    "สถาปัตยกรรม": "Architecture",
    "โมเดลภาพ": "Image models",
    "LoRA (ไม่บังคับ)": "LoRA (optional)",
    "— ไม่ใช้ LoRA —": "— no LoRA —",
    "ขนาดสำเร็จรูป": "Preset sizes",
    "1024 × 1024 (จัตุรัส)": "1024 × 1024 (square)",
    "832 × 1216 (แนวตั้ง)": "832 × 1216 (portrait)",
    "1216 × 832 (แนวนอน)": "1216 × 832 (landscape)",
    "768 × 1344 (แนวตั้งยาว)": "768 × 1344 (tall portrait)",
    "1344 × 768 (แนวนอนยาว)": "1344 × 768 (wide landscape)",
    "กำหนดเอง": "Custom",
    "จำนวนภาพ (n)": "Image count (n)",
    "Seed (เว้นว่าง = สุ่ม)": "Seed (blank = random)",
    "แนบรูปต้นฉบับ (แก้รูป / img2img)": "Attach a source image (edit / img2img)",
    "เอารูปออก": "Remove image",
    "ตอนแนบรูป ระบบจะแก้จากรูปเดิมด้วย img2img ตามค่า Denoise ด้านล่าง (ยิ่งต่ำยิ่งคงรูปเดิมมาก) — ใส่ prompt ให้ชัดว่าอะไรเปลี่ยน/อะไรคงเดิม เช่น “เปลี่ยนร่มเป็นสีน้ำเงิน พื้นหลังถนนฝนตก ตัวหุ่นคงเดิม” · โหมด SDXL แนะนำ prompt ภาษาอังกฤษ (CLIP ไม่ถนัดภาษาไทย) ส่วน FLUX.3 ใส่ไทยได้ดี":
      "With an attached image the system edits the original via img2img using the Denoise value below (lower keeps more of the original) — describe clearly what changes and what stays, e.g. “turn the umbrella blue, rainy street background, keep the figure unchanged” · for SDXL prefer English prompts (CLIP is weak in Thai); FLUX.3 handles Thai well",
    "Denoise (ตอนแนบรูปแก้รูป)": "Denoise (for img2img edits)",
    "หยุด": "Stop",
    "ผลลัพธ์": "Results",
    "ยังไม่มีรูป — สร้างรูปแรกได้เลย": "No images yet — generate the first one",
    "โมเดลภาพในเครื่อง": "Local image models",
    "ไฟล์ใน": "files in",
    "• โหลดเพิ่มหรือลบเพื่อคืนพื้นที่ได้จากเว็บ": "• add or remove files to reclaim space from the web UI",
    "ดาวน์โหลดโมเดลภาพ": "Download image models",
    "กำลังโหลด…": "Loading…",
    "อัปโหลดไฟล์โมเดลจากเครื่องนี้": "Upload a model file from this machine",
    "เลือกชนิดไฟล์ + ไฟล์ — อัปโหลดเสร็จใช้ได้ทันที ไม่ต้องรีสตาร์ท ComfyUI":
      "Pick the file type + file — usable right after upload, no ComfyUI restart needed",
    "ชนิดไฟล์": "File type",
    "ไฟล์": "File",
    "อัปโหลด": "Upload",
    "ค้นหาโมเดล LLM จาก Hugging Face": "Search LLM models on Hugging Face",
    "กรองเฉพาะไฟล์ .gguf • แสดงขนาดและความเข้ากันได้กับ VRAM 12 GB • แนะนำ Q4_K_M":
      "Only .gguf files • shows size and 12 GB VRAM fit • Q4_K_M recommended",
    "โมเดลภาพ (.safetensors)": "Image models (.safetensors)",
    "ค้นหา": "Search",
    "ยอดนิยม:": "Popular:",
    "พิมพ์คำค้นหรือกดปุ่มด้านบน": "Type a query or use the buttons above",
    "ไฟล์โมเดล": "Model files",
    "เลือก repo จากผลค้นหาเพื่อดูไฟล์ .gguf": "Pick a repo from the results to see its .gguf files",
    "เปิดบน Hugging Face": "Open on Hugging Face",
    "ยังไม่ได้เลือก repo": "No repo selected yet",
    "ดาวน์โหลดด้วย URL": "Download by URL",
    "วาง URL ไฟล์โมเดลจาก Hugging Face หรือจากที่อื่นได้เลย — เลือกชนิดปลายทางให้ตรงกับไฟล์ ไฟล์จะลงโฟลเดอร์ที่ถูกต้องของ ComfyUI":
      "Paste a model file URL from Hugging Face or anywhere else — pick the matching destination type and the file lands in the right ComfyUI folder",
    "ตามโหมดค้นหาด้านบน": "based on the search mode above",
    "งานดาวน์โหลด": "Download jobs",
    "อัปเดตอัตโนมัติทุก 2 วินาที • ดาวน์โหลดทำงานต่อแม้ปิดหน้าเว็บ":
      "Updates every 2 seconds • downloads keep running after you close the page",
    "ล้างงานที่จบแล้ว": "Clear finished jobs",
    "ยังไม่มีงานดาวน์โหลด": "No download jobs yet",
    "ดาวน์โหลดทำงานเบื้องหลังต่อแม้ปิดหน้าเว็บ • รองรับ resume จากไฟล์ .part • LLM วางใน ~/.lmstudio/models/<publisher>/<repo>/ • Checkpoint ลง ComfyUI/models/checkpoints/ • UNET/Text Encoder/VAE/LoRA ลงโฟลเดอร์ของมันเองใน ComfyUI/models/":
      "Downloads continue in the background after you close the page • resume from .part files • LLMs go to ~/.lmstudio/models/<publisher>/<repo>/ • checkpoints to ComfyUI/models/checkpoints/ • UNET/Text Encoder/VAE/LoRA into their own folders under ComfyUI/models/",

    /* --- terminal --- */
    "ยังไม่เชื่อมต่อ": "Not connected",
    "เชลล์ของเครื่องนี้ผ่านเว็บ — ต้องเข้าสู่ระบบก่อนเท่านั้น และเปิดได้สูงสุด 3 เชสชันพร้อมกัน (หลาย tab แยกอิสระต่อกัน)":
      "A web shell on this machine — sign-in required, up to 3 independent sessions (each tab is separate)",
    "＋ Tab ใหม่": "+ New tab",
    "เชื่อมต่อ": "Connect",
    "ตัดการเชื่อมต่อ": "Disconnect",
    "กด “เชื่อมต่อ” เพื่อเปิดเชลล์ใหม่ใน tab นี้ (เปิดได้สูงสุด 3 tab)":
      "Press “Connect” to open a shell in this tab (up to 3 tabs)",

    /* --- API --- */
    "เรียก llama.cpp (llama-swap) ผ่านแดชบอร์ดเพื่อวัด token, ความเร็ว, TTFT และเวลาโหลดโมเดลแบบเดียวกับ cloud provider":
      "Calls llama.cpp (llama-swap) through the dashboard to measure tokens, speed, TTFT and load time like a cloud provider",
    "llama-swap ฟังที่พอร์ต 1234 (OpenAI-compatible) และแดชบอร์ดใช้เป็น backend — ระบบจะนับ usage ก็ต่อเมื่อ client เรียกผ่าน URL ด้านบนนี้เท่านั้น (native LM Studio API เดิมถูกยกเลิกแล้ว)":
      "llama-swap listens on port 1234 (OpenAI-compatible) and the dashboard uses it as the backend — usage is only counted when clients call the URL above (the old native LM Studio API was retired)",
    "full (ผู้ดูแล — legacy admin)": "full (owner — legacy admin)",
    "คัดลอกคีย์นี้ตอนนี้": "Copy this key now",
    "— ระบบจะไม่แสดงอีก": "— it will not be shown again",
    "คัดลอก": "Copy",
    "คัดลอก API key นี้": "Copy this API key",
    "เปลี่ยนชื่อ": "Rename",
    "เปลี่ยนชื่อคีย์ (คีย์เดิมใช้งานต่อได้)": "Rename key (the existing key keeps working)",
    "ใส่ชื่อคีย์ก่อน": "Enter a key name first",
    "ชื่อคีย์ยาวไม่เกิน 60 ตัวอักษร": "Key name must be 60 characters or fewer",
    "ต้องระบุชื่อคีย์ใหม่": "Enter a new key name",
    "ชื่อคีย์มีอักขระต้องห้าม": "Key name contains forbidden characters",
    "ต้องระบุ id ของคีย์": "Key id is required",
    "ไม่พบคีย์นี้": "Key not found",
    "ทุก API / key (รวม)": "All APIs / keys (combined)",
    "กราฟและตัวเลขด้านบนแสดงแบบรวมทุก API / key — เลือกคีย์จากเมนูเพื่อดูเฉพาะคีย์นั้น":
      "The charts and numbers above are combined across all APIs / keys — pick a key from the menu to see only that key",
    "Daily requests (30 days) · ทุก API / key": "Daily requests (30 days) · all APIs / keys",
    "llama-swap โหลดโมเดลอัตโนมัติเมื่อเรียก": "llama-swap loads the model automatically when called",
    "• ถ้าเปิด Require API key ให้ใส่": "• if Require API key is on, include it",
    "• endpoint แบบ native ของ LM Studio เดิมถูกยกเลิกแล้ว (คืน 410)": "• the old native LM Studio endpoint was retired (returns 410)",
    "เลือกกราฟ/สถิติแบบรวมทุกคีย์ หรือเฉพาะคีย์เดียว": "Show combined stats for all keys or a single key",
    "ชื่อคีย์ เช่น laptop / bot": "Key name, e.g. laptop / bot",
    "auto (0 = ไม่ offload)": "auto (0 = no offload)",

    /* --- settings: security --- */
    "ความปลอดภัย": "Security",
    "เปลี่ยนรหัสผ่านแอดมินและเปิด 2FA (TOTP) ได้จากที่นี่ ไม่ต้องแก้ไฟล์เอง":
      "Change the admin password and enable 2FA (TOTP) here — no need to edit files",
    "เปลี่ยนรหัสผ่าน": "Change password",
    "รหัสผ่านปัจจุบัน": "Current password",
    "รหัสผ่านใหม่ (อย่างน้อย 8 ตัวอักษร)": "New password (at least 8 characters)",
    "ยืนยันรหัสผ่านใหม่": "Confirm new password",
    "เปลี่ยนแล้วเซสชันเดิมทุกเครื่องถูกยกเลิกทันที (เครื่องนี้จะได้เซสชันใหม่ให้เลย) และรหัสใหม่ถูกเขียนลง":
      "All existing sessions are revoked immediately (this machine gets a new session) and the new password is written to",
    "(สิทธิ์ 0600)": "(mode 0600)",
    "รหัสผ่านปัจจุบัน (ยืนยันตัวตนก่อนตั้งค่า)": "Current password (re-authenticate before changes)",
    "เริ่มตั้งค่า 2FA": "Start 2FA setup",
    "เพิ่มบัญชีในแอป Authenticator (Google/Microsoft/FreeOTP ฯลฯ) ด้วย secret นี้ แล้วกรอกรหัส 6 หลักจากแอปด้านล่าง:":
      "Add an account in your authenticator app (Google/Microsoft/FreeOTP etc.) with this secret, then enter the 6-digit code below:",
    "รหัส 6 หลักจากแอป": "6-digit code from the app",
    "เปิดใช้ 2FA": "Enable 2FA",
    "รหัสกู้คืน — แสดงครั้งเดียว เก็บไว้ที่ปลอดภัย":
      "Recovery codes — shown once, store them safely",
    "(ใช้แทนแอปตอนเข้าไม่ได้ อันละครั้ง):": "(use one when the app is unavailable):",
    "คัดลอกรหัสกู้คืน": "Copy recovery codes",
    "รหัส 2FA หรือรหัสกู้คืน": "2FA code or recovery code",
    "ปิด 2FA": "Disable 2FA",
    "ปิดอยู่ — เปิดใช้เพื่อเพิ่มชั้นป้องกันอีกชั้นเวลาเข้าสู่ระบบ":
      "Disabled — enable it to add a second layer at sign-in",
    "ปิดอยู่": "Disabled",
    "2FA: ปิดอยู่": "2FA: disabled",

    /* --- settings: models service --- */
    "llama-swap (CUDA llama.cpp) ฟังที่": "llama-swap (CUDA llama.cpp) listens on",
    "และสลับโมเดลทีละตัวเพื่อคืน VRAM • config/registry ถูกสร้างจากตัวสแกน GGUF อัตโนมัติ (read-only)":
      "and switches one model at a time to free VRAM • config/registry are generated by the GGUF scanner automatically (read-only)",
    "Rescan / Resync โมเดล": "Rescan / Resync models",
    "โหลดใหม่": "Reload",
    "Rescan จะสแกน": "Rescan scans",
    "แล้วอัปเดต config/registry (ไม่แตะไฟล์โมเดล) • ต้องมีสิทธิ์ sudoers จาก install-llama-swap-root.sh สำหรับ system service":
      "then updates config/registry (model files untouched) • requires the sudoers rule from install-llama-swap-root.sh for the system service",
    "Auto-Unload เมื่อไม่ได้ใช้งาน": "Auto-unload when idle",
    "คืน VRAM อัตโนมัติเมื่อไม่มี request เข้ามาตามเวลาที่กำหนด (มีผลกับ LLM ที่โหลดอยู่)":
      "Free VRAM automatically after the chosen idle time (applies to the loaded LLM)",
    "เปิดใช้งาน": "Enabled",
    "ปิด": "Off",
    "เปิด": "On",
    "10 นาที": "10 minutes",
    "15 นาที": "15 minutes",
    "30 นาที": "30 minutes",
    "60 นาที": "60 minutes",
    "บันทึก": "Save",
    "Unload ตอนนี้": "Unload now",
    "สำรอง Quick Presets, API Gateway Keys, การตั้งค่าต่อโมเดลทั้งหมด, ข้อมูล llama-swap, idle และ benchmark เป็นไฟล์ .json (config ที่ระบบสร้างจะถูกข้าม)":
      "Back up Quick Presets, API gateway keys, all per-model settings, llama-swap data, idle and benchmarks as a .json file (generated config is skipped)",
    "ไฟล์สำรองมี API key hash อยู่ — เก็บไว้ในเครื่องที่เชื่อถือได้เท่านั้น":
      "The backup contains API key hashes — keep it on a trusted machine only",
    "ไฟล์ Backup ไม่มีรหัสผ่านหรือ session secret อยู่ภายใน": "The backup contains no passwords or session secrets",
    "Config Backup / Restore (.zip)": "Config Backup / Restore (.zip)",
    "รวม Presets, ชื่อ API key, per-model configs, idle/benchmarks และ gateway switches เป็นไฟล์ .zip ก้อนเดียว — ไม่มี token หรือ hash ของคีย์อยู่ภายใน":
      "Bundles Presets, API key names, per-model configs, idle/benchmarks and gateway switches into one .zip — no key tokens or hashes are included",
    "Restore จะเขียนทับ presets/model settings/benchmarks และคืนชื่อ API key ให้คีย์เดิมที่ id ตรงกัน (คีย์และ token เดิมไม่ถูกเปลี่ยน) — เก็บไฟล์ zip ไว้ในที่ปลอดภัย":
      "Restore overwrites presets/model settings/benchmarks and restores API key names for existing keys with matching ids (keys and tokens stay unchanged) — keep the zip file safe",
    "Backup config .zip แล้ว — เก็บไฟล์ไว้ในที่ปลอดภัย": "Config .zip backed up — keep it safe",
    "Restore config สำเร็จ": "Config restored",
    "เลือกไฟล์ .zip เท่านั้น": "Pick a .zip file only",
    "ไฟล์ .zip ไม่ถูกต้อง": "Invalid .zip file",
    "ไฟล์ backup ใหญ่เกินกำหนด": "Backup file is too large",
    "ไม่ใช่ไฟล์ Config Backup ของแดชบอร์ดนี้": "This is not a dashboard Config Backup file",
    "ไม่มีไฟล์ zip": "No zip file provided",
    "ไม่พบ manifest.json ในไฟล์ backup": "manifest.json not found in backup file",
    "ไม่รองรับเวอร์ชันไฟล์ backup นี้": "This backup file version is not supported",
    "ชื่อไฟล์ใน zip ไม่ปลอดภัย": "Unsafe file name inside zip",
    "path ใน zip ไม่ปลอดภัย": "Unsafe path inside zip",
    "ไฟล์ใน zip ใหญ่เกินกำหนด": "A file inside the zip is too large",
    "ข้อมูลใน zip ใหญ่เกินกำหนด": "Zip contents are too large",
    "ไฟล์ zip มีจำนวนไฟล์มากเกินกำหนด": "Zip contains too many files",
    "presets.json ไม่ถูกต้อง": "presets.json is invalid",
    "api-keys.json ไม่ถูกต้อง": "api-keys.json is invalid",
    "settings.json ไม่ถูกต้อง": "settings.json is invalid",
    "manifest.json ไม่ถูกต้อง": "manifest.json is invalid",
    "Disk & Cache": "Disk & Cache",
    "พื้นที่ดิสก์รวมและขนาดข้อมูลแต่ละส่วน — ปุ่มเคลียร์จะลบเฉพาะแคช Python":
      "Total disk space and per-area sizes — the clear button removes only Python cache",
    "เคลียร์แคช / ไฟล์ชั่วคราว": "Clear cache / temp files",
    "เคลียร์แคชแล้ว": "Cache cleared",

    /* --- settings: images --- */
    "Open WebUI — สร้างรูปภาพ": "Open WebUI — image generation",
    "เปิดใช้ image generation": "Enable image generation",
    "ให้ LLM ช่วยแต่ง prompt": "Let the LLM write the prompt",
    "โมเดลภาพเริ่มต้น": "Default image model",
    "ขนาดเริ่มต้น": "Default size",
    "ซิงก์โมเดลภาพ": "Sync image models",
    "มีผลกับหน้าแชท Open WebUI. ถ้าเพิ่ม/ลบโมเดลภาพ ให้กดซิงก์โมเดลภาพ":
      "Applies to Open WebUI chat. After adding/removing image models press Sync image models",
    "สถานะ ComfyUI": "ComfyUI status",

    /* --- settings: RGB --- */
    "ไฟ RGB (RAM / เคส)": "RGB lighting (RAM / case)",
    "ควบคุมผ่าน OpenRGB — ตรวจพบ Corsair Vengeance RGB (RAM). ไฟเคสที่ต่อกับ header เมนบอร์ดอาจต้องตั้งใน BIOS":
      "Controlled via OpenRGB — Corsair Vengeance RGB (RAM) detected. Case lighting wired to a motherboard header may need BIOS setup",
    "ปิดไฟ RGB": "Turn RGB off",
    "เปิดไฟ RGB": "Turn RGB on",
    "ตรวจอุปกรณ์": "Scan devices",
    "ใช้สีนี้": "Use this color",
    "เลือกสี": "Pick a color",
    "ปิดไฟอัตโนมัติตอนบูต: เปิด": "Turn off lights at boot: on",

    /* --- settings: optional components --- */
    "คอมโพเนนต์เสริม": "Optional components",
    "dry-run (ไม่ติดตั้งจริง)": "dry-run (no real install)",
    "รีเช็คสถานะ": "Recheck status",
    "ติดตั้ง": "Install",
    "ซ่อน": "Hide",
    "ทำงานอยู่": "running",
    "หยุดอยู่": "stopped",
    "ยังไม่ได้ติดตั้ง": "not installed",
    "งานติดตั้ง:": "Install job:",
    "อัปเดตสถานะคอมโพเนนต์แล้ว": "Component status refreshed",
    "ติดตั้งเฉพาะคอมโพเนนต์ที่เลือกบนเครื่องนี้":
      "Installs only the selected component on this machine",
    "ติดตั้งไปที่ ~/.local/bin/strata": "Installs to ~/.local/bin/strata",
    "ต้องใช้สิทธิ์ root": "Root permission required",
    "รหัส sudo จะถูกส่งผ่านเซสชันนี้ครั้งเดียวและไม่ถูกบันทึก":
      "The sudo password is sent once for this session and is not recorded",
    "รหัสผ่าน sudo": "sudo password",
    "กรุณากรอกรหัส sudo": "Please enter your sudo password",
    "ต้องมีสิทธิ์ root — ระบบจะขอรหัส sudo ครั้งเดียวหากไม่ได้ตั้ง sudo แบบไม่ถามรหัสผ่าน":
      "Requires root — you will be asked for the sudo password once if passwordless sudo is unavailable",
    "โหมด dry-run: ตรวจสอบคำสั่งติดตั้งและแสดงผล โดยไม่เปลี่ยนเครื่อง":
      "dry-run mode: checks the install commands and output without changing the machine",
    "โหมด dry-run: ตรวจสอบคำสั่งอัปเดตและแสดงผล โดยไม่เปลี่ยนเครื่อง":
      "dry-run mode: checks the update commands and output without changing the machine",
    "ไม่มีการดาวน์โหลด/โหลดโมเดล": "No downloads or model loading",
    "อัปเดต Strata engine/components โดยไม่โหลดโมเดลอัตโนมัติ":
      "Updates Strata engine/components without loading models automatically",
    "เริ่ม dry-run": "Start dry-run",

    /* --- settings: power --- */
    "ปิด/รีบูตเครื่องนี้อย่างปลอดภัย — ต้องพิมพ์คำยืนยันและติ๊กยืนยัน แล้วยืนยันในหน้าต่าง (modal) อีกครั้ง • ต้องติดตั้ง sudoers จำกัดคำสั่งจาก installer ก่อน":
      "Reboot or power off this machine safely — type the confirmation word, tick the box, then confirm in the dialog. Requires the limited sudoers rules installed by the installer.",
    "พิมพ์ REBOOT เพื่อยืนยัน": "Type REBOOT to confirm",
    "พิมพ์ SHUTDOWN เพื่อยืนยัน": "Type SHUTDOWN to confirm",
    "ฉันเข้าใจว่าการรีบูตจะตัดการเชื่อมต่อและหยุดงานที่กำลังทำงานทั้งหมด":
      "I understand a reboot disconnects clients and stops running work.",
    "ฉันเข้าใจว่าการปิดเครื่องจะตัดการเชื่อมต่อ และต้องเปิดเครื่องด้วยมือ":
      "I understand a shutdown disconnects clients and needs a physical power-on.",
    "รีบูตเครื่อง": "Reboot",
    "ปิดเครื่อง": "Shut down",

    /* --- settings: info panel --- */
    "ความปลอดภัย (Single Admin)": "Security (single admin)",
    "เข้าสู่ระบบด้วยรหัสผ่านเดียวจาก": "Sign in with the single password from",
    "• Session เป็น HttpOnly Cookie (SameSite=Lax)": "• the session is an HttpOnly cookie (SameSite=Lax)",
    "รหัสผ่าน": "Password",
    "แก้": "edit",
    "ใน": "in",
    "แล้วรีสตาร์ต service — session เดิมจะถูกยกเลิกทันที":
      "then restart the service — existing sessions are revoked immediately",
    "mode : single admin password password : text remember : 30 วัน fallback : 12 ชั่วโมง (ไม่เลือกจำ) cookie : HttpOnly · SameSite=Lax · Secure=false source : dashboard/.env":
      "mode : single admin password · password : text · remember : 30 days · fallback : 12 hours (no remember) · cookie : HttpOnly · SameSite=Lax · Secure=false · source : dashboard/.env",
    "“จำการเข้าสู่ระบบ” 30 วัน • ถ้าไม่ได้เลือกจะหมดอายุใน 12 ชั่วโมง • รองรับ HTTP บน Tailscale (ไม่บังคับ Secure)":
      "“Remember me” lasts 30 days • otherwise the session expires in 12 hours • HTTP over Tailscale supported (Secure optional)",

    /* --- models: load dialog --- */
    "ตั้งค่าการโหลดโมเดลนี้": "Configure how this model loads",
    "ค่าที่บันทึกไว้จะถูกเก็บแยกต่อโมเดลและเขียนลง config ของ llama-swap ก่อนโหลด (context/flags ใช้กับทุกช่องทาง รวมถึง Open WebUI/API ด้วย) — เปิดหน้าตั้งค่าโมเดลเพื่อแก้ค่าขั้นสูงทั้งหมดได้":
      "Saved values are stored per model and written into the llama-swap config before loading (context/flags apply to every client, including Open WebUI/API) — open the model settings page for all advanced values",
    "Context length (ตัวเลือกสำเร็จรูป)": "Context length (presets)",
    "กำหนดเอง (พิมพ์ด้านล่าง)": "Custom (type below)",
    "Context length (พิมพ์เลขเอง)": "Context length (enter a number)",
    "GPU layers (ตัวเลือก)": "GPU layers (presets)",
    "99 (ทั้งหมด — แนะนำ)": "99 (all — recommended)",
    "0 (ปิด GPU)": "0 (GPU off)",
    "Cache reuse (0 = ปิด)": "Cache reuse (0 = off)",
    "auto (ไม่ใส่ flag)": "auto (no flag)",
    "ประมาณการ VRAM (ตาม context/การโหลดที่เลือก)": "Estimated VRAM (for the selected context/load)",
    "คำนวณ": "Calculate",
    "เทียบกับการ์ด 12 GB": "compared with the 12 GB card",
    "ประมาณการ System RAM (Estimated RAM)": "Estimated system RAM",
    "รวมน้ำหนักที่ offload ไป CPU + KV cache": "CPU-offloaded weights + KV cache",
    "llama-swap จะเริ่ม": "llama-swap will start",
    "และโหลดโมเดลให้อัตโนมัติเมื่อส่ง request แรก (ทดสอบด้วย chat completion ขนาดสั้น) — บันทึกค่าตั้งแต่โมเดลนี้ก่อนโหลด; ค่า context/flags จะถูกสร้างใหม่ทันที (โหลดได้ทีละโมเดลเพื่อคืน VRAM เมื่อสลับ)":
      "and load the model automatically on the first request (checked with a short chat completion) — saves these settings for this model before loading; context/flags are regenerated immediately (one model at a time, VRAM is freed on switch)",
    "ตั้งค่าละเอียดทั้งหมด (b/ub/threads/cache ฯลฯ)…": "All advanced settings (b/ub/threads/cache etc.)…",
    "↺ คืนค่าโหลดเริ่มต้น": "↺ Reset load defaults",
    "ตั้งค่าโมเดล": "Model settings",
    "Backend ของโมเดล": "Model backend",
    "Backend ที่ใช้รันโมเดลนี้": "Backend used to run this model",
    "llama-swap (ค่าเริ่มต้น)": "llama-swap (default)",
    "Strata (แยกพอร์ต)": "Strata (separate port)",
    "Strata port (แยกจาก llama-swap)": "Strata port (separate from llama-swap)",
    "Strata ไม่รองรับสถาปัตยกรรมนี้ — เลือก llama-swap": "Strata does not support this architecture — choose llama-swap",
    "ยังไม่ได้ติดตั้ง Strata — ติดตั้งได้จากแผง Components หรือ ./install.sh --with-strata":
      "Strata is not installed — install it from the Components panel or run ./install.sh --with-strata",
    "Strata port ต้องเป็นจำนวนเต็ม 1–65535": "Strata port must be an integer from 1 to 65535",
    "Strata port ต้องอยู่ระหว่าง 1–65535": "Strata port must be between 1 and 65535",
    "ระบุ Strata port (1–65535)": "Enter a Strata port (1–65535)",
    "บันทึก backend เป็น llama-swap แล้ว — llama-swap โหลดโมเดลนี้ตามปกติ":
      "Backend saved as llama-swap — llama-swap loads this model as usual",
    "การโหลดโมเดล (llama-server / llama-swap)": "Model loading (llama-server / llama-swap)",
    "การโหลดโมเดล": "Model loading",
    "ตั้งค่า context, GPU layers, flash attention, KV cache ฯลฯ แยกต่อโมเดล — บันทึกแล้วระบบจะ resync config ของ llama-swap ให้ทันที (มีผลเมื่อโหลดโมเดลครั้งถัดไป ถ้าโหลดอยู่ให้ Unload แล้ว Load ใหม่)":
      "Configure context, GPU layers, flash attention, KV cache etc. per model — saving resyncs the llama-swap config immediately (applies on the next load; if loaded, Unload then Load again)",
    "ตัวเลือกโหลดขั้นสูง (batch / threads / jinja / mlock / flags เพิ่มเติม)":
      "Advanced load options (batch / threads / jinja / mlock / extra flags)",
    "ตัวเลือกโหลดขั้นสูง": "Advanced load options",
    "Extra flags (ต่อท้าย command ของ llama-server)": "Extra flags (appended to the llama-server command)",
    "ใช้ Jinja template (--jinja)": "Use Jinja template (--jinja)",
    "Lock หน่วยความจำ (--mlock)": "Lock memory (--mlock)",
    "ไม่ใช้ mmap (--no-mmap)": "Disable mmap (--no-mmap)",
    "ประมาณการ VRAM (ตามค่าที่แก้)": "Estimated VRAM (for the edited values)",
    "การตั้งค่าการ predict / แชท (มีผลกับแชทในแดชบอร์ด)": "Prediction / chat settings (apply to dashboard chat)",
    "โหมด Thinking": "Thinking mode",
    "auto / ลบค่าที่ตั้งไว้": "auto / clear the value",
    "เปิด (on)": "on",
    "ปิด (off)": "off",
    "Stop strings (บรรทัดละ 1 ค่า)": "Stop strings (one per line)",
    "Operation fields อื่น ๆ / ค่าเฉพาะโมเดล (JSON)": "Other operation fields / model-specific values (JSON)",
    "ใช้สำหรับ key ที่ไม่มีในฟอร์ม เช่น": "For keys not in the form, e.g.",
    "หรือ": "or",
    ". ค่าที่มีในฟอร์มด้านบนจะถูกใช้ทับ key เดียวกัน": ". Values set in the form above override the same key",
    "สรุปค่าตั้งค่าโมเดล (operation + load)": "Model settings summary (operation + load)",
    "เปิดหน้า Load": "Open the Load dialog",
    "ล้าง operation ทั้งหมด": "Clear all operation fields",
    "สร้าง/แก้ไขปุ่ม Quick Switch บนหน้าแรก": "Create/edit Quick Switch buttons on the overview",
    "รายการที่มีอยู่": "Existing entries",
    "💬 Chat ทั่วไป": "💬 General chat",
    "แก้ไข": "Edit",
    "ลบ": "Delete",
    "🧹 คืน VRAM ทั้งหมด": "🧹 Free all VRAM",
    "ชื่อ preset": "Preset name",
    "— ไม่เลือก —": "— none —",
    "ไปที่แชทหลังโหลด": "Go to chat after loading",
    "ใช่": "Yes",
    "ไม่": "No",
    "เป็นปุ่มคืน VRAM (unload all)": "Acts as a free-VRAM button (unload all)",
    "โหลด Embedding คู่ด้วย": "Also load the embedding model",
    "คืนค่าเริ่มต้น": "Reset to defaults",
    "บันทึก preset": "Save preset",
    "16 รูป": "16 images",
    "ลบรูป": "Delete image",
    "ลบโมเดลออกจากดิสก์": "Delete model from disk",
    "4 โมเดล": "4 models",
    "พร้อมใช้": "Ready",
    "3 งาน": "3 jobs",
    "ภาพ": "Image",
    "เสร็จสิ้น": "Completed",
    "ซ่อน": "Hide",
    "Tab 1 · ไม่ได้เชื่อมต่อ": "Tab 1 · not connected",
    "โหลดแล้ว": "Loaded",
    "— ใช้ค่าเริ่มต้นของ connection —": "— use the connection default —",

    /* --- overview / live values --- */
    "llama-swap ไม่ตอบสนอง — ตรวจสอบ service ก่อนใช้งาน": "llama-swap is not responding — check the service before use",
    "loading": "Loading",
    "กำลังคำนวณ…": "Calculating…",
    "กำลังบันทึก…": "Saving…",
    "กำลังตรวจสอบ…": "Checking…",
    "กำลังตรวจสอบสถานะ…": "Checking status…",
    "กำลังโหลด presets…": "Loading presets…",
    "กำลังโหลด…": "Loading…",
    "ประเมินไม่ได้": "Cannot estimate",
    "พอดีกับการ์ด": "fits the card",
    "ใกล้เต็ม — อาจใช้ RAM ช่วย": "nearly full — may spill to RAM",

    /* --- toasts / dialogs (app.js) --- */
    "ยกเลิก": "Cancel",
    "ยืนยัน": "Confirm",
    "คืนค่า presets เริ่มต้นแล้ว": "Presets reset to defaults",
    "คืน Quick Presets เป็นค่าเริ่มต้น? (preset ที่สร้างเองจะหาย)":
      "Reset Quick Presets to defaults? (custom presets will be lost)",
    "คืนค่าโหลดเริ่มต้นแล้ว": "Load defaults restored",
    "คืนค่าโหลดเริ่มต้นในฟอร์มแล้ว — กด Load now เพื่อบันทึก (ค่าขั้นสูงที่ตั้งไว้ยังคงอยู่)":
      "Load defaults restored in the form — press Load now to save (advanced values are kept)",
    "คืนค่าการโหลดเริ่มต้นทั้งหมดของโมเดลนี้? (context / GPU layers / flash / KV cache / flags ขั้นสูง — ส่วน operation/chat ไม่ถูกลบ)":
      "Reset all load settings for this model? (context / GPU layers / flash / KV cache / advanced flags — operation/chat settings are kept)",
    "คืน VRAM แล้ว": "VRAM freed",
    "ล้าง operation fields แล้ว": "Operation fields cleared",
    "ล้าง operation fields ทั้งหมดของโมเดลนี้? (ค่า load ยังอยู่)":
      "Clear all operation fields for this model? (load settings are kept)",
    "ลบ preset แล้ว": "Preset deleted",
    "บันทึกค่าการโหลดโมเดลแล้ว": "Model load settings saved",
    "บันทึกการตั้งค่าโมเดลแล้ว — llama-swap ใช้ operation fields กับแชทครั้งถัดไป (temperature/system/thinking ฯลฯ)":
      "Model settings saved — llama-swap applies the operation fields to the next chat (temperature/system/thinking etc.)",
    "หยุด ComfyUI service? งานสร้างรูปที่กำลังทำจะหยุดตาม":
      "Stop the ComfyUI service? Running image jobs will stop too.",
    "กด “เชื่อมต่อ” เพื่อเปิดเชลล์ใหม่ใน tab นี้ (เปิดได้สูงสุด 3 tab)":
      "Press “Connect” to open a shell in this tab (up to 3 tabs)",
    "ยังไม่มี preset": "No presets yet",
    "ไม่มี generation ที่กำลังทำงาน": "No generation is running",

    /* --- power modal --- */
    "ยืนยันรีบูตเครื่อง?": "Reboot this machine?",
    "ทุกบริการและงานที่กำลังทำงานจะหยุดชั่วคราว และการเชื่อมต่อจะหลุด เครื่องจะกลับมาเองในไม่กี่นาที":
      "All services pause, running jobs stop and every connection drops. The host comes back on its own in a few minutes.",
    "รีบูตเลย": "Reboot now",
    "ยืนยันปิดเครื่อง?": "Power off this machine?",
    "เครื่องจะปิดและไม่กลับมาเอง — ต้องมีคนกดเปิดเครื่องที่หน้าตู้/ปุ่มเครื่อง จึงจะเข้าใช้งานได้อีกครั้ง":
      "The host powers off and stays off. Remote access stops until someone powers it on physically.",
    "ปิดเครื่องเลย": "Shut down now",
    "กรุณาติ๊กยืนยันก่อนรีบูต": "Tick the confirmation box before rebooting",
    "กรุณาติ๊กยืนยันก่อนปิดเครื่อง": "Tick the confirmation box before shutting down",
    "ต้องพิมพ์ REBOOT (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยัน": "Type REBOOT (all caps) to confirm",
    "ต้องพิมพ์ SHUTDOWN (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยัน": "Type SHUTDOWN (all caps) to confirm",
    "ยังไม่ได้ส่งคำสั่ง — พิมพ์ REBOOT ให้ตรง": "Command not sent — type REBOOT exactly",
    "ยังไม่ได้ส่งคำสั่ง — พิมพ์ SHUTDOWN ให้ตรง": "Command not sent — type SHUTDOWN exactly",
    "ส่งคำสั่งรีบูตแล้ว": "Reboot command sent",
    "ส่งคำสั่งปิดเครื่องแล้ว": "Shutdown command sent",
    "เครื่องจะรีบูตใน 2 วินาที": "The machine reboots in 2 seconds",
    "เครื่องจะปิดใน 2 วินาที": "The machine powers off in 2 seconds",

    /* --- misc dialogs --- */
    "ยังไม่มี preset — กด “จัดการ presets” เพื่อสร้าง": "No presets yet — press “Manage presets” to create one",
    "Export ไว้แชร์ preset ให้เครื่องอื่น หรือ Import ไฟล์จากคนอื่น — ระบบจะเพิ่มเป็นรายการใหม่และไม่ทับ id เดิม":
      "Export to share presets with another machine or Import someone else's file — entries are added as new items and existing ids are never overwritten",
    "ไม่พบรายการ presets ในข้อมูลที่ import": "No presets found in the import data",
    "ไม่พบ preset ที่ถูกต้องในไฟล์": "No valid presets found in this file",
    "ไม่พบ presets ในไฟล์ JSON นี้": "No presets found in this JSON file",
    "ไม่พบ preset นี้": "Preset not found",
    "ข้อมูล import ต้องเป็น JSON object/array": "Import data must be a JSON object/array",
    "Preset นี้ยังไม่ได้เลือกโมเดล": "This preset has no model selected",
    "ใส่ชื่อ preset ก่อน": "Enter a preset name first",
    "ต้องเป็น JSON object": "Must be a JSON object",
    "ต้องตั้งค่าครั้งแรกก่อน": "First-run setup is required",
    "ต้องเข้าสู่ระบบใหม่": "Please sign in again",
    "ไม่พบโมเดลนี้ในรายการ": "This model is not in the list",
    "ลองกดคำนวณอีกครั้ง": "Try calculating again",
    "ไม่พบอุปกรณ์ RGB": "No RGB devices found",
    "ค่าประมาณจากขนาดไฟล์ GGUF + KV cache ตามชนิด cache/context":
      "Estimated from the GGUF file size + KV cache for the cache/context type",
    "แก้ไขจากค่าเริ่มต้น (ยังไม่บันทึก)": "Edited from default (not saved)",
    "2FA ยังไม่ได้เปิด": "2FA is not enabled",
    "LM Studio model download API ถูกยกเลิก — ใช้ Downloads (Hugging Face/URL) แทน":
      "The LM Studio model download API was retired — use Downloads (Hugging Face/URL) instead",
    "LM Studio model download API ถูกยกเลิกแล้ว — ใช้ Downloads (Hugging Face/URL) หรือวางไฟล์ .gguf ใน ~/.lmstudio/models แล้วกด Resync":
      "The LM Studio model download API was retired — use Downloads (Hugging Face/URL) or place a .gguf in ~/.lmstudio/models and press Resync",
    "LM Studio native /api/v1/chat ถูกยกเลิกแล้ว — ใช้ POST /v1/chat/completions (OpenAI-compatible) แทน":
      "The LM Studio native /api/v1/chat was retired — use POST /v1/chat/completions (OpenAI-compatible) instead",
    "LM Studio native model API ถูกยกเลิกแล้ว — llama-swap โหลด/unload โมเดลอัตโนมัติผ่าน /v1/chat/completions":
      "The LM Studio native model API was retired — llama-swap loads/unloads models automatically through /v1/chat/completions",
    "Origin ไม่ตรงกับ Host": "Origin does not match Host",
    "extra_flags ไม่ถูกต้อง": "Invalid extra_flags",
    "kind ไม่ถูกต้อง": "Invalid kind",
    "path ไม่ปลอดภัย": "Unsafe path",
    "การตั้งค่า llama-swap ถูกสร้างจากตัวสแกนโมเดลโดยอัตโนมัติ — ใช้ action=resync เพื่อสแกน/รีโหลด config หรือ /api/service/restart เพื่อรีสตาร์ตบริการ":
      "The llama-swap config is generated by the model scanner automatically — use action=resync to rescan/reload the config or /api/service/restart to restart the service",
    "ขั้นตอนนี้ปิดแล้ว": "This step is closed",
    "ชื่อผู้ใช้ต้องเป็น a-z, 0-9, _ . @ - ยาว 2-48 ตัว": "Username must use a-z, 0-9, _ . @ - and be 2-48 characters",
    "ต้องการ Content-Length": "Content-Length required",
    "ต้องการ WebSocket": "WebSocket required",
    "ต้องตั้งค่าครั้งแรกก่อน": "First-run setup is required",
    "ต้องยืนยันการปิดเครื่อง (confirm: true)": "Shutdown confirmation required (confirm: true)",
    "ต้องยืนยันการรีบูต (confirm: true)": "Reboot confirmation required (confirm: true)",
    "ต้องเข้าสู่ระบบก่อน": "Please sign in first",
    "นามสกุลไฟล์ไม่รองรับสำหรับชนิดนี้": "This file extension is not supported for the selected type",
    "บัญชีแอดมินถูกสร้างแล้ว": "The admin account has already been created",
    "พิมพ์ REBOOT (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยันการรีบูตเครื่อง": "Type REBOOT (all caps) to confirm the reboot",
    "พิมพ์ SHUTDOWN (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยันการปิดเครื่อง": "Type SHUTDOWN (all caps) to confirm the shutdown",
    "ยังไม่มีบัญชีแอดมิน — ต้องตั้งค่าครั้งแรกก่อน": "No admin account yet — first-run setup is required",
    "ยังไม่ได้เริ่มตั้งค่า 2FA": "2FA setup has not started",
    "รหัส 2FA ไม่ถูกต้อง": "Invalid 2FA code",
    "รหัส 2FA ไม่ถูกต้อง — ลองใหม่": "Invalid 2FA code — try again",
    "รหัสจากแอปไม่ถูกต้อง": "Invalid code from the app",
    "รหัสผ่านกับรหัสยืนยันไม่ตรงกัน": "Password and confirmation do not match",
    "รหัสผ่านต้องยาวอย่างน้อย 10 ตัวอักษร": "Password must be at least 10 characters",
    "รหัสผ่านปัจจุบันไม่ถูกต้อง": "Current password is incorrect",
    "รหัสผ่านยาวเกินไป": "Password is too long",
    "รหัสผ่านไม่ถูกต้อง": "Incorrect password",
    "รหัสใหม่กับรหัสยืนยันไม่ตรงกัน": "New password and confirmation do not match",
    "รองรับเฉพาะไฟล์รูป .png/.jpg/.jpeg/.webp/.gif": "Only .png/.jpg/.jpeg/.webp/.gif images are supported",
    "ระบบบังคับเปิด 2FA (SETUP_REQUIRE_2FA=true) — ตั้งค่าไม่ครบไม่ได้": "2FA is enforced (SETUP_REQUIRE_2FA=true) — setup cannot be skipped",
    "อัปโหลดไม่สมบูรณ์": "Upload incomplete",
    "เครื่องจะปิดใน 2 วินาที": "The machine powers off in 2 seconds",
    "เครื่องจะรีบูตใน 2 วินาที": "The machine reboots in 2 seconds",
    "เปิด 2FA อยู่แล้ว — ปิดก่อนเพื่อตั้งค่าใหม่": "2FA is already enabled — disable it before setting it up again",
    "ไม่พบ Terminal session": "Terminal session not found",
    "ไม่พบตัวสแกนโมเดล": "Model scanner not found",
    "ไม่พบโมเดลนี้ใน registry ของ llama-swap — กด Resync หรือตรวจสอบชื่อโมเดล":
      "This model is not in the llama-swap registry — press Resync or check the model name",
    "ไม่มี secret ค้างอยู่ — เริ่มตั้งค่าใหม่": "No pending secret — start the setup again",
    "ไม่ได้อยู่ในขั้นตอนตั้งค่า 2FA": "Not in the 2FA setup flow",
    "ยังไม่มีผล benchmark": "No benchmark results yet",
    "Chat ทั่วไป": "General chat",
    "รูปต้นฉบับที่จะแก้ไข": "Source image to edit",
    "ไปข้อความล่าสุด": "Jump to latest message",
    "ค้นหา เช่น gemma, qwen, llama, deepseek…": "Search e.g. gemma, qwen, llama, deepseek…",
    "ค้นหาโมเดล…": "Search models…",
    "พิมพ์ข้อความ… (Enter ส่ง, Shift+Enter ขึ้นบรรทัดใหม่)": "Type a message… (Enter sends, Shift+Enter for a new line)",
    "เช่น --no-warmup หรือ -ot \".ffn_.*_exps.=CPU\"": "e.g. --no-warmup or -ot \".ffn_.*_exps.=CPU\"",
    "เช่น -ot \".ffn_.*_exps.=CPU\"": "e.g. -ot \".ffn_.*_exps.=CPU\"",
    "เช่น Coding, Chat, Anime": "e.g. Coding, Chat, Anime",
    "เว้นว่าง = ไม่ตั้ง system prompt": "Blank = no system prompt",
    "เว้นว่าง = ไม่ตั้งค่า": "Blank = no value",
    "Language / ภาษา": "Language",
    "ตั้งค่าโมเดล (load: context/flags + thinking/sampling)": "Model settings (load: context/flags + thinking/sampling)",
    "รัน prompt มาตรฐานและวัด TTFT / tok/s / peak VRAM": "Run a standard prompt and measure TTFT / tok/s / peak VRAM",
    "Cannot load logs": "Cannot load logs",
    "— ไม่ใช้ LoRA —": "— no LoRA —",
    "คุณ": "You",
    "เสร็จ": "Done",
    "ยกเลิกแล้ว": "Cancelled",

    /* --- setup / installation --- */
    "ติดตั้ง / Setup": "Install / Setup",
    "3 ขั้นตอน: บัญชีแอดมิน → 2FA → ใช้งานได้": "3 steps: admin account → 2FA → ready",
    "บัญชีแอดมิน": "Admin account",
    "เข้าใช้งาน": "Ready to use",
    "เปิด Setup Wizard": "Open Setup Wizard",
    "เปิด Setup Wizard (ตั้งค่าแล้ว)": "Open Setup Wizard (configured)",
    "หน้าเข้าสู่ระบบ": "Login page",
    "ตรวจสถานะอีกครั้ง": "Check status again",
    "บังคับ 2FA ตอนติดตั้ง": "Require 2FA at setup",
    "ผู้ใช้": "User",
    "ตั้งค่าความปลอดภัย": "Security settings",
    "รายการที่ติดตั้ง": "Installed components",
    "ตัวเลือกติดตั้ง": "Install options",
    "เริ่มติดตั้ง": "Base install",
    "ครบชุด": "Everything",
    "component เสริมทั้งหมดเป็น optional (ปิดไว้เป็นค่าเริ่มต้น) — รัน install.sh ซ้ำด้วย flag ที่ต้องการเพื่อเพิ่มได้โดยไม่ลบข้อมูลเดิม; OpenRGB ไม่ได้ติดตั้งจะซ่อนการ์ด RGB ในหน้าเว็บ และ Strata ใช้พอร์ตแยก (ค่าเริ่มต้น 8080) โดยไม่โหลดโมเดลอัตโนมัติ":
      "All extra components are optional (off by default) — rerun install.sh with the flags you want to add them without deleting existing data; when OpenRGB is not installed the RGB card is hidden in the UI, and Strata uses a separate port (default 8080) without loading models automatically",
    "ค่าที่รองรับ: --with-openwebui, --with-comfyui, --with-openrgb, --with-strata และ --without-* เพื่อปิด":
      "Supported flags: --with-openwebui, --with-comfyui, --with-openrgb, --with-strata and --without-* to disable",
    "ยังตั้งค่าไม่ครบ": "Setup incomplete",
    "ตั้งค่าครบแล้ว": "Setup complete",
    "ต้องทำ": "To do",
    "รอ": "Waiting",
    "ค้างอยู่": "Pending",
    "ยังไม่ได้สร้างบัญชีแอดมิน": "Admin account not created yet",
    "ผูกแอป Authenticator แล้ว": "Authenticator app linked",
    "ต้องสแกน QR และยืนยันรหัส 6 หลัก": "Scan the QR and verify the 6-digit code",
    "จะทำหลังสร้างบัญชี": "Available after creating the account",
    "ยังไม่พร้อม": "Not ready",
    "ตั้งค่าให้ครบก่อนเข้าแดชบอร์ด": "Finish setup before opening the dashboard",
    "เข้าใช้งานแดชบอร์ดได้": "Dashboard is ready to use",
    "2FA เปิดอยู่": "2FA enabled",
    "ยังไม่เปิด 2FA": "2FA not enabled",
    "บังคับ": "Required",
    "ไม่บังคับ": "Optional",
    "ไม่ตอบสนอง": "Not responding",
    "ตรวจไม่ได้": "Unavailable",
    "สถานะ llama-swap อ่านไม่ได้": "Could not read llama-swap status",
    "ติดตั้งแล้ว": "Installed",
    "เชื่อมต่อ Open WebUI ได้ · ซิงก์โมเดลภาพได้": "Open WebUI reachable · image models can sync",
    "ไม่ได้ติดตั้ง": "Not installed",
    "optional — ติดตั้งด้วย --with-openwebui": "optional — install with --with-openwebui",
    "optional — ติดตั้งด้วย --with-comfyui": "optional — install with --with-comfyui",
    "optional — ติดตั้งด้วย --with-openrgb (ซ่อนการ์ด RGB)": "optional — install with --with-openrgb (RGB card hidden)",
    "optional — ติดตั้งด้วย --with-strata": "optional — install with --with-strata",
    "ติดตั้งแล้ว (ทำงานอยู่)": "Installed (running)",
    "ติดตั้งแล้ว (หยุดอยู่)": "Installed (stopped)",
    "สถานะ Strata อ่านไม่ได้": "Could not read Strata status",
    "กำลังทำงาน": "Running",
    "อุปกรณ์": "device(s)",
    "ตรวจพบ": "Detected",
    "ไม่พร้อม": "Not ready",
    "โหลดไม่ได้": "Cannot load",
    "เช็คอัปเดต": "Check for updates",
    "กำลังเช็คอัปเดต…": "Checking for updates…",
    "กำลังอัปเดต…": "Updating…",
    "กำลังติดตั้ง…": "Installing…",
    "ผิดพลาด": "Error",
    "ไม่ทราบเวอร์ชัน": "Version unknown",
    "ทุกคอมโพเนนต์เป็นเวอร์ชันล่าสุดแล้ว": "All components are up to date",
    "อัปเดตคอมโพเนนต์นี้เป็นเวอร์ชันล่าสุด — ข้อมูล/การตั้งค่าเดิมถูกเก็บไว้":
      "Update this component to the latest version — existing data/settings are kept",

    /* --- chat history / attachments / library --- */
    "Refresh": "Refresh",
    "ประวัติแชท": "Chat history",
    "ล้างประวัติ": "Clear history",
    "ยังไม่มีประวัติ": "No history yet",
    "แชทใหม่": "New chat",
    "ลบแชทนี้": "Delete this chat",
    "ซ่อน Open WebUI": "Hide Open WebUI",
    "ซ่อน Playground": "Hide Playground",
    "แสดง Playground": "Show Playground",
    "ซ่อนแผง Playground": "Hide Playground panel",
    "แสดงแผง Playground": "Show Playground panel",
    "แนบไฟล์ข้อความ": "Attach text file",
    "แนบรูปภาพ": "Attach image",
    "เอาไฟล์ออก": "Remove file",
    "บันทึกและส่งใหม่": "Save & resend",
    "สร้างใหม่": "Regenerate",
    "คัดลอก prompt": "Copy prompt",
    "Image Library": "Image Library",
    "กำลังโหลดคลังรูป…": "Loading image library…",
    "ทุกโมเดล": "All models",
    "ค้นหา prompt / โมเดล / LoRA…": "Search prompt / model / LoRA…",
    "ค้นหาในคลังรูป": "Search image library",
    "กรองตามโมเดล": "Filter by model",
    "จำนวนต่อหน้า": "Items per page",
    "ล้างตัวกรอง": "Clear filters",
    "โหลดเพิ่ม": "Load more",
    "ยังไม่มีรูปในคลัง — รูปที่สร้างจะแสดงที่นี่": "No images in the library yet — generated images will appear here",
    "ไม่พบรูปที่ตรงกับตัวกรอง": "No images match the filters",
    "ไม่ทราบโมเดล": "Unknown model",
    "ลบรูปภาพ": "Delete image",
    "ไม่สามารถกู้คืนได้": "This cannot be undone",
    "ต้องสลับโมเดลก่อนสร้างรูป": "Swap models before generating",
    "RAM/VRAM ไม่พอสำหรับโมเดลภาพพร้อมโมเดลที่โหลดอยู่": "Not enough RAM/VRAM for the image model together with the loaded model",
    "สลับและสร้างรูป": "Swap and generate",
    "ข้อความว่าง": "Message is empty",
    "ไม่พบข้อความผู้ใช้ให้สร้างใหม่": "No user message to regenerate from",
    "ล้างประวัติแชทแล้ว": "Chat history cleared",

    /* --- logs 2.0 / power / health / system ops / danger zone --- */
    "กำลังโหลดข้อมูล log…": "Loading log data…",
    "ทุกระดับ": "All levels",
    "ค้นหา log…": "Search logs…",
    "ค้นหา log": "Search logs",
    "หมวด log": "Log categories",
    "ระดับ log": "Log level",
    "(ไม่มีรายการ log ตามตัวกรองนี้)": "(No log lines match these filters)",
    "Prune / หมุนไฟล์ log?": "Prune / rotate log files?",
    "ลบไฟล์ log ที่เก่าเกินกำหนดและหมุนไฟล์ที่ใหญ่เกินขีดจำกัด — ไม่แตะ log ปัจจุบันที่ยังใช้งานอยู่":
      "Remove expired log backups and rotate files over the size limit — current active logs are untouched",
    "กำลังโหลดข้อมูลการใช้ไฟ…": "Loading power usage…",
    "ช่วงเวลา Power": "Power period",
    "เฉลี่ย": "Average",
    "สูงสุด": "Peak",
    "พลังงาน": "Energy",
    "ช่วงเวลา / bucket": "Window / bucket",
    "ข้อมูลล่าสุด": "Latest sample",
    "ตัวอย่างล่าสุด": "Latest sample",
    "กำลังตรวจสอบสถานะบริการ…": "Checking service status…",
    "สถานะ": "Status",
    "ล้มเหลวต่อเนื่อง": "Consecutive failures",
    "ตรวจล่าสุด": "Last check",
    "สำเร็จล่าสุด": "Last OK",
    "Restart ล่าสุด": "Last restart",
    "กำลัง restart": "Restarting",
    "ไม่ใช่": "No",
    "เปิด auto-restart เมื่อล้มเหลวครบเกณฑ์": "Auto-restart after reaching failure threshold",
    "เกณฑ์ล้มเหลว (1-20)": "Failure threshold (1-20)",
    "ตรวจทุก (วินาที 2-3600)": "Check every (seconds 2-3600)",
    "บันทึกการตั้งค่า": "Save settings",
    "ตรวจตอนนี้": "Check now",
    "ยังไม่มีเหตุการณ์": "No incidents yet",
    "ไม่มีข้อผิดพลาดล่าสุด": "No recent error",
    "บันทึกการตั้งค่า Health Monitor แล้ว": "Health Monitor settings saved",
    "fail_threshold ต้องเป็นจำนวนเต็ม 1-20": "fail_threshold must be an integer 1-20",
    "interval_sec ต้องอยู่ระหว่าง 2-3600": "interval_sec must be between 2 and 3600",
    "อัปเดต / Rollback": "Update / Rollback",
    "กำลังตรวจสอบสถานะ repo…": "Checking repository status…",
    "ตรวจอัปเดต (fetch)": "Check updates (fetch)",
    "เงื่อนไข repo": "Repo state",
    "เป้าหมาย Rollback (tag / commit — เว้นว่างใช้ backup ล่าสุด)": "Rollback target (tag / commit — blank uses latest backup)",
    "ตัวเลือก": "Options",
    "Restart llama-swap หลังอัปเดต / rollback": "Restart llama-swap after update / rollback",
    "คืน state snapshot ตอน rollback": "Restore state snapshot on rollback",
    "อัปเดตโค้ด (git pull --ff-only)": "Update code (git pull --ff-only)",
    "ประวัติการอัปเดต / Rollback": "Update / rollback history",
    "สะอาด": "Clean",
    "พร้อม": "Ready",
    "ไม่ใช่ git": "Not a git repo",
    "ไม่ทราบ": "Unknown",
    "ล่าสุดแล้ว": "Up to date",
    "มีอัปเดต": "Update available",
    "นำหน้า upstream": "Ahead of upstream",
    "fetch ไม่สำเร็จ": "Fetch failed",
    "ยังไม่มี backup tag": "No backup tags yet",
    "ยังไม่มีประวัติการอัปเดต / rollback": "No update / rollback history yet",
    "สำเร็จ": "OK",
    "ไม่สำเร็จ": "Failed",
    "อัปเดตโค้ดจาก upstream?": "Update code from upstream?",
    "Rollback โค้ด?": "Rollback code?",
    "อัปเดต": "Update",
    "Reset AI เป็นค่าเริ่มต้น": "Reset AI to defaults",
    "ล้าง presets, idle, benchmarks และ per-model overrides กลับค่าเริ่มต้น โดยไม่แตะบัญชี/คีย์ API/โมเดล/ประวัติ":
      "Reset presets, idle, benchmarks and per-model overrides to defaults without touching auth/API keys/models/history",
    "กด “เตรียม Reset” เพื่อดูล่วงหน้าว่าอะไรจะถูกล้างและอะไรถูกเก็บไว้":
      "Press “Prepare reset” to preview what will be cleared and what is kept",
    "เตรียม Reset": "Prepare reset",
    "ยืนยัน Reset AI": "Confirm Reset AI",
    "จะล้าง / Resets": "Will reset / Resets",
    "เก็บไว้ / Kept": "Kept / Retained",
    "ยังไม่เตรียม": "Not prepared yet",
    "ต้องเตรียมใหม่": "Prepare again",
    "พร้อมยืนยัน": "Ready to confirm",
    "Reset แล้ว": "Reset complete",
    "ยืนยัน Reset AI?": "Confirm Reset AI?",
    "กด “เตรียม Reset” ก่อน": "Press “Prepare reset” first",
    "challenge หมดอายุแล้ว — กด “เตรียม Reset” ใหม่": "Challenge expired — press “Prepare reset” again",
    "challenge ใช้ไม่ได้หรือหมดอายุ — กด “เตรียม Reset” ใหม่": "Challenge invalid or expired — press “Prepare reset” again",
    "ลบ AI ออกจากเครื่อง (Delete AI)": "Delete AI from this machine (Delete AI)",
    "ถอนการติดตั้ง llama-swap / dashboard / บริการเสริมตามตัวเลือก ต้องยืนยันด้วยข้อความ DELETE AI":
      "Uninstall llama-swap / dashboard / optional services per selected options — confirmation requires typing DELETE AI",
    "โหลดแผน": "Load plan",
    "สถานะ script": "Script status",
    "จะลบ / Removes": "Will remove / Removes",
    "เก็บไว้ / Keeps": "Kept / Keeps",
    "ตัวเลือกเพิ่มเติม": "Additional options",
    "เก็บ dashboard ไว้ (ไม่ลบ service/state)": "Keep dashboard (do not remove service/state)",
    "ลบโมเดลด้วย (--purge-models)": "Also delete models (--purge-models)",
    "ลบ ComfyUI ด้วย (--purge-comfyui)": "Also delete ComfyUI (--purge-comfyui)",
    "ลบ repo ด้วย (--purge-repo)": "Also delete repo (--purge-repo)",
    "คำสั่งรันด้วยมือ (ถ้าไม่มี sudoers / script)": "Manual command (if sudoers / script is unavailable)",
    "โหลดแผน / ตรวจสอบ": "Load plan / inspect",
    "ลบ AI ออกจากเครื่อง…": "Delete AI from this machine…",
    "พร้อมใช้ (sudoers)": "Ready (sudoers)",
    "ยังไม่ติดตั้ง — ใช้คำสั่งมือ": "Not installed — use manual command",
    "พร้อมส่งคำสั่ง": "Ready to send",
    "ต้องใช้คำสั่งมือ": "Manual command required",
    "กำลังลบ": "Deleting",
    "อันตราย": "Danger",
    "ตรวจสอบรายการและตัวเลือก แล้วกด “ลบ AI ออกจากเครื่อง…” (ต้องพิมพ์ DELETE AI)":
      "Review the list and options, then press “Delete AI from this machine…” (requires typing DELETE AI)",
    "ยังไม่พบ uninstall script/sudoers — ใช้คำสั่งรันด้วยมือด้านบน หรือกดยืนยันเพื่อให้เซิร์ฟเวอร์ตรวจอีกครั้ง":
      "No uninstall script/sudoers found — use the manual command above, or confirm to let the server check again",
    "กำลังขอ challenge สำหรับลบ AI…": "Requesting challenge for Delete AI…",
    "กำลังส่งคำสั่งลบ AI…": "Sending Delete AI command…",
    "ยืนยันลบ AI ออกจากเครื่อง?": "Confirm Delete AI from this machine?",
    "ลบ AI": "Delete AI",
    "ส่งคำสั่งลบ AI แล้ว — ระบบจะเริ่มในไม่ช้า": "Delete AI command sent — it will start shortly",
    "กด “โหลดแผน / ตรวจสอบ” ก่อน": "Press “Load plan / inspect” first",
    "โหลดข้อมูล log ไม่สำเร็จ": "Cannot load log metadata"
  };

  /* ------------------------------------------------------------------------
     Pattern rules for text assembled at runtime. Applied in order.
     Each entry: [RegExp, replacement function].
     ---------------------------------------------------------------------- */
  var RULES = [
    [/^ผู้ใช้ (.+?) พร้อมใช้งาน$/, function (m) { return "User " + m[1] + " is ready"; }],
    [/^ตรวจไม่พบ llama-swap ที่ (.+)$/, function (m) { return "llama-swap not responding at " + m[1]; }],
    [/^(\d+) อุปกรณ์ · การ์ด RGB แสดงอยู่$/, function (m) { return m[1] + " device(s) · RGB card visible"; }],
    [/^(\d+)\/(\d+) ติดตั้งแล้ว$/, function (m) { return m[1] + "/" + m[2] + " installed"; }],
    [/^อุปกรณ์ #(\d+)$/, function (m) { return "Device #" + m[1]; }],
    [/^โหลดไม่ได้: (.+)$/, function (m) { return "Cannot load: " + m[1]; }],
    [/^ตรวจ RGB ไม่สำเร็จ: (.+)$/, function (m) { return "RGB check failed: " + m[1]; }],
    [/^สั่งไฟ RGB ไม่สำเร็จ: (.+)$/, function (m) { return "RGB command failed: " + m[1]; }],
    [/^ปิดไฟ RGB แล้ว \((\d+) อุปกรณ์\)$/, function (m) { return "RGB turned off (" + m[1] + " device(s))"; }],
    [/^เปิดไฟ RGB แล้ว \((\d+) อุปกรณ์\)$/, function (m) { return "RGB turned on (" + m[1] + " device(s))"; }],
    [/^(.*?) · การ์ด RGB แสดงอยู่$/, function (m) { return m[1] + " · RGB card visible"; }],
    [/^(.*?) · ซ่อน\/แสดงการ์ด RGB อัตโนมัติ$/, function (m) { return m[1] + " · RGB card auto-hidden/shown"; }],
    [/^พร้อมใช้งาน • llama-swap v(.+?) • โหลดอยู่ (\d+) โมเดล • มี (\d+) โมเดลใน registry$/,
      function (m) { return "Ready • llama-swap v" + m[1] + " • " + m[2] + " loaded • " + m[3] + " models in the registry"; }],
    [/^ค่าเริ่มต้น (.+?) · สูงสุดของโมเดล (.+?) · flags: (.+)$/,
      function (m) { return "Default " + m[1] + " · model max " + m[2] + " · flags: " + m[3]; }],
    [/^ค่าเริ่มต้น (.+?) · สูงสุดของโมเดล (.+?) · แก้ไขจากค่าเริ่มต้น \(ยังไม่บันทึก\)$/,
      function (m) { return "Default " + m[1] + " · model max " + m[2] + " · edited from default (not saved)"; }],
    [/^ค่าเริ่มต้น (.+?) · สูงสุดของโมเดล (.+)$/,
      function (m) { return "Default " + m[1] + " · model max " + m[2]; }],
    [/^context ที่ใช้ (.+?) · สูงสุด (.+?) · ตั้งค่าเอง$/,
      function (m) { return "context " + m[1] + " used · max " + m[2] + " · custom"; }],
    [/^context ที่ใช้ (.+?) · สูงสุด (.+)$/,
      function (m) { return "context " + m[1] + " used · max " + m[2]; }],
    [/^กำลังโหลด (.+?) ผ่าน llama-swap…$/, function (m) { return "Loading " + m[1] + " via llama-swap…"; }],
    [/^โหลด (.+?) แล้ว$/, function (m) { return "Loaded " + m[1]; }],
    [/^กำลัง ([^ ]+) ComfyUI…$/, function (m) { return "ComfyUI: " + m[1] + "…"; }],
    [/^ComfyUI (.*?) สำเร็จ( · พร้อมใช้งาน)?$/, function (m) { return "ComfyUI " + m[1] + " succeeded" + (m[2] ? " · ready" : ""); }],
    [/^ComfyUI (.*?) ไม่สำเร็จ$/, function (m) { return "ComfyUI " + m[1] + " failed"; }],
    [/^ComfyUI (.*?) ไม่สำเร็จ: (.+)$/, function (m) { return "ComfyUI " + m[1] + " failed: " + m[2]; }],
    [/^คืน VRAM แล้ว · unload (\d+) โมเดล(.*)$/, function (m) { return "VRAM freed · unloaded " + m[1] + " model(s)" + (m[2] || ""); }],
    [/^ลบ (.+?) แล้ว · คืนพื้นที่ (.+?) GB$/, function (m) { return "Deleted " + m[1] + " · freed " + m[2] + " GB"; }],
    [/^บันทึก preset “(.+?)” แล้ว$/, function (m) { return "Preset “" + m[1] + "” saved"; }],
    [/^ลบ preset “(.+?)”\?$/, function (m) { return "Delete preset “" + m[1] + "”?"; }],
    [/^ลบโมเดล “(.+?)” ออกจากดิสก์ถาวร\?(.*)$/, function (m) { return "Permanently delete model “" + m[1] + "” from disk?" + m[2]; }],
    [/^ยกเลิก (\d+) stream แล้ว$/, function (m) { return "Aborted " + m[1] + " stream(s)"; }],
    [/^ใช้ธีม (.+) แล้ว$/, function (m) { return "Theme set to " + m[1]; }],
    [/^(\d+) (นาที|ชั่วโมง)$/, function (m) { return m[1] + " " + (m[2] === "นาที" ? "minutes" : "hours"); }],
    [/^(\d+) \/ หน้า$/, function (m) { return m[1] + " / page"; }],
    [/^(\d+) ไฟล์$/, function (m) { return m[1] + " files"; }],
    [/^คลังรูปในเครื่อง · (\d+) ชุด · (.+?)(?: · (.+))?$/, function (m) {
      return "Local image library · " + m[1] + " entries · " + m[2] + (m[3] ? " · " + m[3] : "");
    }],
    [/^(\d+) รูป · (\d+)\/(\d+) ชุด$/, function (m) { return m[1] + " images · " + m[2] + "/" + m[3] + " entries"; }],
    [/^โหลดสถิติคลังรูปไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load library stats: " + m[1]; }],
    [/^โหลดคลังรูปไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load image library: " + m[1]; }],
    [/^โหลดคลังรูปเพิ่มไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load more images: " + m[1]; }],
    [/^ลบรูปแล้ว · คืนพื้นที่ (.+)$/, function (m) { return "Image deleted · freed " + m[1]; }],
    [/^ลบรูปไม่สำเร็จ: (.+)$/, function (m) { return "Delete image failed: " + m[1]; }],
    [/^ลบรูป “(.+?)” ออกจากแกลเลอรีและดิสก์ถาวร\?$/, function (m) { return "Delete image “" + m[1] + "” from the gallery and disk permanently?"; }],
    [/^(\d+) ข้อความ$/, function (m) { return m[1] + " messages"; }],
    [/^(\d+) ข้อความ · (.+)$/, function (m) { return m[1] + " messages · " + m[2]; }],
    [/^ลบแชทนี้ออกจากประวัติ\?$/, function () { return "Delete this chat from history?"; }],
    [/^ล้างประวัติแชททั้งหมดในเบราว์เซอร์นี้\?$/, function () { return "Clear all chat history in this browser?"; }],
    [/^รอคำตอบเสร็จก่อน(.+)$/, function (m) { return "Wait for the response to finish before " + m[1]; }],
    [/^ไฟล์ (.+) ใหญ่เกิน 200 KB$/, function (m) { return "File " + m[1] + " exceeds 200 KB"; }],
    [/^อ่านไฟล์ (.+) ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot read file " + m[1] + ": " + m[2]; }],
    [/^(.+) ไม่ใช่ไฟล์รูปภาพ$/, function (m) { return m[1] + " is not an image file"; }],
    [/^รูป (.+) ใหญ่เกิน 5 MB$/, function (m) { return "Image " + m[1] + " exceeds 5 MB"; }],
    [/^อ่านรูป (.+) ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot read image " + m[1] + ": " + m[2]; }],
    [/^ต้องใช้ VRAM เพิ่มประมาณ (.+) GB$/, function (m) { return "Needs about " + m[1] + " GB more VRAM"; }],
    [/^ต้องใช้ประมาณ (.+)$/, function (m) { return "Needs about " + m[1]; }],
    [/^RAM\/VRAM ไม่พอ: (.+)$/, function (m) { return "Not enough RAM/VRAM: " + m[1]; }],
    [/^โมเดล: (.+)$/, function (m) { return "Model: " + m[1]; }],
    [/^ไฟล์: (\d+) รูป$/, function (m) { return "Files: " + m[1] + " image(s)"; }],
    [/^ไม่สำเร็จ: (.+)$/, function (m) { return "Failed: " + m[1]; }],
    [/^(\d+) รูป$/, function (m) { return m[1] + " images"; }],
    [/^(\d+) งาน$/, function (m) { return m[1] + " jobs"; }],
    [/^(\d+) โมเดล$/, function (m) { return m[1] + " models"; }],
    [/^(\d+) ผล$/, function (m) { return m[1] + " results"; }],
    [/^Tab (\d+) · ไม่ได้เชื่อมต่อ$/, function (m) { return "Tab " + m[1] + " · not connected"; }],
    [/^(.+?) · แก้จากรูปต้นฉบับ$/, function (m) { return m[1] + " · edit from source image"; }],
    [/^(.+?) GB · พร้อมใช้กับ CheckpointLoaderSimple$/, function (m) { return m[1] + " GB · ready for CheckpointLoaderSimple"; }],
    [/^GPU layers (.+?): (\d+)% ของ layers$/, function (m) { return "GPU layers " + m[1] + ": " + m[2] + "% of layers"; }],
    [/^MoE CPU offload: ~(\d+)% routed experts ไป System RAM$/,
      function (m) { return "MoE CPU offload: ~" + m[1] + "% of routed experts in system RAM"; }],
    [/^MoE model — ยังไม่เปิด CPU offload \(ทุกลูกถ่วงอยู่บน VRAM\)$/,
      function () { return "MoE model — CPU offload is off (all experts on VRAM)"; }],
    [/^เสี่ยงเกิน RAM เครื่อง \((.+?) GB\)$/, function (m) { return "Exceeds system RAM (" + m[1] + " GB)"; }],
    [/^เสี่ยงเกิน VRAM — ค่าประมาณอาจเกินการ์ด$/, function () { return "Exceeds VRAM — the estimate may not fit the card"; }],
    [/^⚠ เกิน context สูงสุดของโมเดล( — อาจโหลดไม่สำเร็จ)?$/,
      function (m) { return "⚠ Exceeds the model's max context" + (m[1] ? " — loading may fail" : ""); }],
    [/^⚠ พบอักขระหน้าตาคล้ายจุด \((.+?)\) ใน Extra flags — ระบบจะแปลงเป็น \. อัตโนมัติเมื่อบันทึก$/,
      function (m) { return "⚠ Dot-like characters (" + m[1] + ") in Extra flags — they will be converted to . on save"; }],
    [/^แปลงอักขระคล้ายจุดใน Extra flags (\d+) ตัวเป็น \. แล้ว$/,
      function (m) { return "Converted " + m[1] + " dot-like characters in Extra flags to ."; }],
    [/^แปลงอักขระ (\d+) เป็น \. \(dot\) อัตโนมัติแล้ว$/,
      function (m) { return "Converted " + m[1] + " characters to . (dot) automatically"; }],
    [/^จะคืนพื้นที่ประมาณ (.+?) GB$/, function (m) { return "Will free about " + m[1] + " GB"; }],
    [/^ค่าเริ่มต้น (.+)$/, function (m) { return "Default " + m[1]; }],
    [/^สูงสุดของโมเดล (.+)$/, function (m) { return "Model maximum " + m[1]; }],
    [/^context ที่ใช้ (.+)$/, function (m) { return "context " + m[1] + " used"; }],
    [/^(.+?) ต้องระบุตัวเลข$/, function (m) { return m[1] + " must be a number"; }],
    [/^(.+?) ต้องเป็นจำนวนเต็ม$/, function (m) { return m[1] + " must be an integer"; }],
    [/^(.+?) ต้องอยู่ระหว่าง (.+?)$/, function (m) { return m[1] + " must be between " + m[2]; }],
    [/^(.+?) ต้องเป็นหนึ่งใน (.+)$/, function (m) { return m[1] + " must be one of " + m[2]; }],
    [/^(.+?) ต้องเป็นตัวเลข$/, function (m) { return m[1] + " must be a number"; }],
    [/^บันทึกค่าโหลดแล้ว แต่ resync llama-swap ไม่สำเร็จ: (.+)$/,
      function (m) { return "Load settings saved, but the llama-swap resync failed: " + m[1]; }],

    /* --- logs 2.0 / power --- */
    [/^พิมพ์ (.+) เพื่อยืนยัน$/, function (m) { return "Type " + m[1] + " to confirm"; }],
    [/^([\d,]+) บรรทัด · หมวด (.+?)(?: · ระดับ (.+?))?(?: · ค้นหา “(.+)”)?$/,
      function (m) { return m[1] + " lines · category " + m[2] + (m[3] ? " · level " + m[3] : "") + (m[4] ? " · search “" + m[4] + "”" : ""); }],
    [/^(\d+) หมวด · (.+) · เก็บย้อนหลัง (.+?) วัน · สูงสุด (.+?) \/ ไฟล์ · (.+?) backups$/,
      function (m) { return m[1] + " categories · " + m[2] + " · retention " + m[3] + " days · max " + m[4] + " / file · " + m[5] + " backups"; }],
    [/^โหลดข้อมูล log ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load log metadata: " + m[1]; }],
    [/^Cannot load logs: (.+)$/, function (m) { return "Cannot load logs: " + m[1]; }],
    [/^Prune log แล้ว · ลบ ([\d,]+) ไฟล์$/, function (m) { return "Log pruned · removed " + m[1] + " file(s)"; }],
    [/^Prune log ไม่สำเร็จ: (.+)$/, function (m) { return "Prune log failed: " + m[1]; }],
    [/^(Now|Hour|Day|Week|Month|Year) · อัปเดต (.+?) · ตัวอย่างทุก (.+?) วิ · เก็บย้อนหลัง (.+?) วัน(?: · ช่วง (.+?) นาที)?$/,
      function (m) { return m[1] + " · updated " + m[2] + " · samples every " + m[3] + "s · retention " + m[4] + " days" + (m[5] ? " · window " + m[5] + " min" : ""); }],
    [/^(.+) · ไม่มีข้อมูล$/, function (m) { return m[1] + " · no data"; }],
    [/^โหลดข้อมูลการใช้ไฟไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load power usage: " + m[1]; }],

    /* --- optional components --- */
    [/^(\d+)\/(\d+) ติดตั้งแล้ว$/, function (m) { return m[1] + "/" + m[2] + " installed"; }],
    [/^(?:(.+?) · )?port (\d+) · (ทำงานอยู่|หยุดอยู่)$/, function (m) {
      return (m[1] ? m[1] + " · " : "") + "port " + m[2] + " · " + (m[3] === "ทำงานอยู่" ? "running" : "stopped");
    }],
    [/^ติดตั้ง (.+)\?$/, function (m) { return "Install " + m[1] + "?"; }],
    [/^เริ่มติดตั้ง (.+?)( \(dry-run\))?…$/, function (m) { return "Starting install of " + m[1] + (m[2] || "") + "…"; }],
    [/^ติดตั้ง (.+?) เสร็จ( \(dry-run\))?$/, function (m) { return m[1] + " installed" + (m[2] || ""); }],
    [/^ติดตั้ง (.+?) ไม่สำเร็จ$/, function (m) { return m[1] + " install failed"; }],
    [/^เริ่มติดตั้งไม่สำเร็จ: (.+)$/, function (m) { return "Cannot start install: " + m[1]; }],
    [/^อัปเดต (.+?)\?$/, function (m) { return "Update " + m[1] + "?"; }],
    [/^เริ่มอัปเดต (.+?)( \(dry-run\))?…$/, function (m) { return "Starting update of " + m[1] + (m[2] || "") + "…"; }],
    [/^เช็คอัปเดตไม่สำเร็จ: (.+)$/, function (m) { return "Update check failed: " + m[1]; }],
    [/^พบอัปเดต (\d+) รายการ$/, function (m) { return m[1] + " update(s) available"; }],
    [/^(.+?) · ยังไม่ได้ติดตั้ง$/, function (m) { return m[1] + " · not installed"; }],
    [/^(.+?) · ทำงานอยู่$/, function (m) { return m[1] + " · running"; }],
    [/^(.+?) · หยุดอยู่$/, function (m) { return m[1] + " · stopped"; }],
    [/^อัปเดต (.+?) เสร็จ( \(dry-run\))?$/, function (m) { return m[1] + " updated" + (m[2] || ""); }],
    [/^อัปเดต (.+?) ไม่สำเร็จ$/, function (m) { return m[1] + " update failed"; }],
    [/^เริ่มอัปเดตไม่สำเร็จ: (.+)$/, function (m) { return "Cannot start update: " + m[1]; }],

    /* --- Strata backend --- */
    [/^สถาปัตยกรรม: (.+?) · รองรับ: (.+)$/,
      function (m) { return "Architecture: " + m[1] + " · Supported: " + m[2]; }],
    [/^สถาปัตยกรรม: (.+?) · Strata (รองรับ|ไม่รองรับ) \((.+)\)$/,
      function (m) { return "Architecture: " + m[1] + " · Strata " + (m[2] === "รองรับ" ? "supported" : "unsupported") + " (" + m[3] + ")"; }],
    [/^Strata ยังไม่ทำงานที่ (.+?) — เริ่มด้วยคำสั่งด้านล่าง \(แยกพอร์ตจาก llama-swap\)$/,
      function (m) { return "Strata is not running at " + m[1] + " — start it with the command below (separate port from llama-swap)"; }],
    [/^Strata ทำงานอยู่ที่ (.+?) — แชทของโมเดลนี้จะส่งไป Strata โดยไม่โหลดผ่าน llama-swap$/,
      function (m) { return "Strata is running at " + m[1] + " — chat for this model goes to Strata without loading via llama-swap"; }],
    [/^Strata พร้อมใช้งาน \(พอร์ตแยก (.+?)\) — เลือก Strata เพื่อใช้ backend นี้$/,
      function (m) { return "Strata is available (separate port " + m[1] + ") — select Strata to use this backend"; }],
    [/^Strata · แยกพอร์ต (.+?) · (ทำงานอยู่|หยุดอยู่|ยังไม่ได้ติดตั้ง)$/,
      function (m) {
        var st = m[2] === "ทำงานอยู่" ? "running" : (m[2] === "หยุดอยู่" ? "stopped" : "not installed");
        return "Strata · separate port " + m[1] + " · " + st;
      }],
    [/^บันทึก backend เป็น Strata \(พอร์ต (.+?)\) แล้ว — แชทของโมเดลนี้จะส่งไป Strata โดยไม่โหลดผ่าน llama-swap$/,
      function (m) { return "Backend saved as Strata (port " + m[1] + ") — chat for this model goes to Strata without loading via llama-swap"; }],

    /* --- health monitor --- */
    [/^บริการ (.+?) · (.+?) · ตรวจทุก (.+?) วิ · เกณฑ์ (.+?) ครั้ง · cooldown (.+?) วิ$/,
      function (m) { return "Service " + m[1] + " · " + m[2] + " · check every " + m[3] + "s · threshold " + m[4] + "x · cooldown " + m[5] + "s"; }],
    [/^ข้อผิดพลาดล่าสุด: (.+)$/, function (m) { return "Last error: " + m[1]; }],
    [/^ตรวจแล้ว: ปกติ · (.+)$/, function (m) { return "Checked: healthy · " + m[1]; }],
    [/^ตรวจแล้ว: ผิดปกติ(?: — (.+))?$/, function (m) { return "Checked: unhealthy" + (m[1] ? " — " + m[1] : ""); }],
    [/^ตรวจสถานะไม่สำเร็จ: (.+)$/, function (m) { return "Health check failed: " + m[1]; }],
    [/^Restart llama-swap แล้ว(?: \((.+)\))?$/, function (m) { return "llama-swap restarted" + (m[1] ? " (" + m[1] + ")" : ""); }],
    [/^Restart ไม่สำเร็จ: (.+)$/, function (m) { return "Restart failed: " + m[1]; }],
    [/^Restart llama-swap ไม่สำเร็จ: (.+)$/, function (m) { return "llama-swap restart failed: " + m[1]; }],
    [/^บันทึกการตั้งค่าไม่สำเร็จ: (.+)$/, function (m) { return "Cannot save settings: " + m[1]; }],

    /* --- system update / rollback --- */
    [/^สกปรก · ([\d,]+) ไฟล์$/, function (m) { return "Dirty · " + m[1] + " file(s)"; }],
    [/^โค้ดล่าสุดแล้ว และ repo สะอาด$/, function () { return "Code is up to date and the repo is clean"; }],
    [/^โค้ดล่าสุดแล้ว · มีไฟล์แก้ค้าง ([\d,]+) ไฟล์ — ต้อง commit\/stash ก่อนอัปเดต$/,
      function (m) { return "Code is up to date · " + m[1] + " dirty file(s) — commit/stash before updating"; }],
    [/^มี commit ใหม่ที่ upstream ([\d,]+) รายการ(?: · มีไฟล์แก้ค้าง ([\d,]+) ไฟล์)?$/,
      function (m) { return "New commits at upstream: " + m[1] + (m[2] ? " · dirty files: " + m[2] : ""); }],
    [/^git fetch ไม่สำเร็จ: (.+)$/, function (m) { return "git fetch failed: " + m[1]; }],
    [/^ไม่สามารถเทียบ commit กับ upstream ได้$/, function () { return "Cannot compare commit with upstream"; }],
    [/^ยังไม่ได้ตั้ง upstream ให้ branch นี้$/, function () { return "No upstream configured for this branch"; }],
    [/^นำหน้า upstream ([\d,]+) รายการ$/, function (m) { return "Ahead of upstream by " + m[1] + " commit(s)"; }],
    [/^อัปเดตล่าสุดแล้ว$/, function () { return "Already up to date"; }],
    [/^อัปเดตแล้ว (.+?) → (.+?)( · restart llama-swap แล้ว)?$/,
      function (m) { return "Updated " + m[1] + " → " + m[2] + (m[3] ? " · llama-swap restarted" : ""); }],
    [/^อัปเดตไม่สำเร็จ: (.+)$/, function (m) { return "Update failed: " + m[1]; }],
    [/^Rollback แล้ว (.+?) → (.+?) \((.+?)\)( · restart llama-swap แล้ว)?$/,
      function (m) { return "Rolled back " + m[1] + " → " + m[2] + " (" + m[3] + ")" + (m[4] ? " · llama-swap restarted" : ""); }],
    [/^Rollback ไม่สำเร็จ: (.+)$/, function (m) { return "Rollback failed: " + m[1]; }],

    /* --- reset / delete AI --- */
    [/^พร้อมยืนยัน · ต้องพิมพ์ (.+?) ในหน้าต่างยืนยัน · challenge หมดอายุใน (.+?) วินาที · backup: (.+)$/,
      function (m) { return "Ready · type " + m[1] + " in the confirmation dialog · challenge expires in " + m[2] + "s · backup: " + m[3]; }],
    [/^เตรียม Reset ไม่สำเร็จ: (.+)$/, function (m) { return "Prepare reset failed: " + m[1]; }],
    [/^Reset สำเร็จ · presets (.+?) · idle (.+?) · benchmarks (.+?) · model configs ที่ลบ (.+?) · backup (.+)$/,
      function (m) { return "Reset complete · presets " + m[1] + " · idle " + m[2] + " · benchmarks " + m[3] + " · model configs removed " + m[4] + " · backup " + m[5]; }],
    [/^Reset ไม่สำเร็จ: (.+)$/, function (m) { return "Reset failed: " + m[1]; }],
    [/^โหลดแผนลบ AI ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load Delete AI plan: " + m[1]; }],
    [/^ส่งคำสั่งลบ AI แล้ว · เริ่มใน (.+?) วิ · (.+)$/, function (m) { return "Delete AI command sent · starts in " + m[1] + "s · " + m[2]; }],
    [/^ลบ AI ไม่สำเร็จ: (.+)$/, function (m) { return "Delete AI failed: " + m[1]; }],
    [/^ลบ AI ถูกบล็อก: (.+?) — ใช้คำสั่งรันด้วยมือด้านบน$/, function (m) { return "Delete AI blocked: " + m[1] + " — use the manual command above"; }]
  ];

  var lang = "th";
  var textOriginals = new WeakMap();
  var attrOriginals = new WeakMap();
  var missing = new Set();
  var observer = null;
  var writing = false;

  function normalize(s) {
    return s.replace(/\s+/g, " ").trim();
  }

  function lookup(raw) {
    var core = raw.trim();
    if (!core) return null;

    // only translate if the text still contains Thai
    if (!THAI.test(core)) return null;

    var key = normalize(core);
    if (Object.prototype.hasOwnProperty.call(EXACT, key)) return EXACT[key];

    for (var i = 0; i < RULES.length; i++) {
      var m = key.match(RULES[i][0]);
      if (m) return RULES[i][1](m);
    }

    missing.add(key);
    return null;
  }

  function withSpacing(original, translated) {
    var lead = original.match(/^\s*/)[0];
    var tail = original.match(/\s*$/)[0];
    return lead + translated + tail;
  }

  var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1 };

  function translateTextNode(node) {
    var current = node.nodeValue;
    if (current == null || !current.trim()) return;

    var parent = node.parentNode;
    if (parent && parent.tagName && SKIP_TAGS[parent.tagName]) return;

    var original = textOriginals.get(node);

    if (original == null) {
      if (!THAI.test(current)) return;
      original = current;
      textOriginals.set(node, original);
    } else if (!writing && THAI.test(current) && current !== original) {
      // the app rendered new Thai copy into this node — refresh the source
      original = current;
      textOriginals.set(node, original);
    }

    if (lang === "th") {
      if (current !== original) {
        writing = true;
        node.nodeValue = original;
        writing = false;
      }
      return;
    }

    if (!THAI.test(original)) return;
    var out = lookup(original);
    if (out == null) {
      // untranslatable: leave Thai rather than break the layout
      return;
    }
    var replacement = withSpacing(original, out);
    if (current !== replacement) {
      writing = true;
      node.nodeValue = replacement;
      writing = false;
    }
  }

  function translateAttr(el, name) {
    var current = el.getAttribute(name);
    if (current == null || current === "") return;

    var store = attrOriginals.get(el);
    var known = store && store[name] != null;

    if (!known) {
      if (!THAI.test(current)) return;
      if (!store) {
        store = Object.create(null);
        attrOriginals.set(el, store);
      }
      store[name] = current;
    } else if (!writing && THAI.test(current) && current !== store[name]) {
      store[name] = current;
    }

    if (lang === "th") {
      if (current !== store[name]) {
        writing = true;
        el.setAttribute(name, store[name]);
        writing = false;
      }
      return;
    }

    var out = lookup(store[name]);
    if (out == null) return;
    var replacement = out;
    if (current !== replacement) {
      writing = true;
      el.setAttribute(name, replacement);
      writing = false;
    }
  }

  function translateElement(el) {
    for (var i = 0; i < ATTRS.length; i++) {
      if (el.hasAttribute && el.hasAttribute(ATTRS[i])) translateAttr(el, ATTRS[i]);
    }
  }

  function translateTree(root) {
    if (!root) return;
    if (root.nodeType === Node.TEXT_NODE) {
      translateTextNode(root);
      return;
    }
    if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE) return;

    if (root.nodeType === Node.ELEMENT_NODE) translateElement(root);

    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, null);
    var node = walker.currentNode;
    while (node) {
      if (node.nodeType === Node.TEXT_NODE) translateTextNode(node);
      else translateElement(node);
      node = walker.nextNode();
    }
  }

  function startObserver() {
    if (observer || typeof MutationObserver === "undefined") return;
    observer = new MutationObserver(function (mutations) {
      if (writing) return;
      for (var i = 0; i < mutations.length; i++) {
        var m = mutations[i];
        if (m.type === "characterData") {
          translateTextNode(m.target);
        } else if (m.type === "childList") {
          for (var j = 0; j < m.addedNodes.length; j++) translateTree(m.addedNodes[j]);
        } else if (m.type === "attributes" && m.attributeName) {
          translateAttr(m.target, m.attributeName);
        }
      }
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ATTRS
    });
  }

  function updateSwitcher() {
    var label = document.getElementById("langLabel");
    if (label) label.textContent = lang === "en" ? "EN" : "TH";
    var themeBtn = document.getElementById("themeBtn");
    if (themeBtn) themeBtn.title = lang === "en" ? "Change theme" : "เปลี่ยนธีม";
  }

  function applyAll() {
    document.documentElement.setAttribute("lang", lang === "en" ? "en" : "th");
    translateTree(document.documentElement);
    updateSwitcher();
  }

  function setLang(next, persist) {
    lang = next === "en" ? "en" : "th";
    applyAll();
    if (persist !== false) {
      try { localStorage.setItem(STORAGE_KEY, lang); } catch (e) {}
    }
    return lang;
  }

  function init() {
    try {
      lang = localStorage.getItem(STORAGE_KEY) === "en" ? "en" : "th";
    } catch (e) {
      lang = "th";
    }
    applyAll();
    startObserver();
  }

  window.LMI18N = {
    init: init,
    setLang: setLang,
    getLang: function () { return lang; },
    t: function (text) { return lookup(text) || text; },
    missing: function () { return Array.from(missing); },
    apply: applyAll
  };
})();
