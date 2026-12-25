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

  var STORAGE_KEY = "arch-local-ai.lang";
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
    "ไม่พบ GPU": "No GPU",
    "ไม่พบ GPU · ใช้ CPU backend ได้": "No GPU · CPU backend available",
    "ความเร็ว decode ล่าสุด ไม่รวมเวลา TTFT/prefill": "Latest decode speed, excluding TTFT/prefill",
    "ความเร็ว decode เฉพาะช่วงสร้างคำตอบ ไม่รวม TTFT": "Decode speed during generation only, excluding TTFT",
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
    "ดาวน์โหลดทำงานเบื้องหลังต่อแม้ปิดหน้าเว็บ • รองรับ resume จากไฟล์ .part • LLM วางใน ~/.local/share/arch-local-ai/models/<publisher>/<repo>/ • Checkpoint ลง ComfyUI/models/checkpoints/ • UNET/Text Encoder/VAE/LoRA ลงโฟลเดอร์ของมันเองใน ComfyUI/models/":
      "Downloads continue in the background after you close the page • resume from .part files • LLMs go to ~/.local/share/arch-local-ai/models/<publisher>/<repo>/ • checkpoints to ComfyUI/models/checkpoints/ • UNET/Text Encoder/VAE/LoRA into their own folders under ComfyUI/models/",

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
    "llama-swap ฟังที่พอร์ต 1234 (OpenAI-compatible) และแดชบอร์ดใช้เป็น backend — ระบบจะนับ usage ก็ต่อเมื่อ client เรียกผ่าน URL ด้านบนนี้เท่านั้น (native API เดิมถูกยกเลิกแล้ว)":
      "llama-swap listens on port 1234 (OpenAI-compatible) and the dashboard uses it as the backend — usage is only counted when clients call the URL above (the old native API was retired)",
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
    "• endpoint แบบ native เดิมถูกยกเลิกแล้ว (คืน 410)": "• the old native endpoint was retired (returns 410)",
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
    "สร้างรหัสกู้คืนใหม่": "Regenerate recovery codes",
    "กรอกรหัสผ่านและรหัส 2FA/กู้คืนก่อนสร้างรหัสใหม่": "Enter your password and 2FA/recovery code before regenerating codes",
    "สร้างรหัสกู้คืนใหม่? รหัสเก่าทั้งหมดจะใช้ไม่ได้ทันที": "Regenerate recovery codes? All old codes will stop working immediately",
    "สร้างรหัสกู้คืนใหม่แล้ว — รหัสเก่าใช้ไม่ได้ เก็บรหัสใหม่ไว้ให้ปลอดภัย": "Recovery codes regenerated — old codes no longer work; store the new codes safely",
    "สร้างรหัสกู้คืนใหม่แล้ว": "Recovery codes regenerated",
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
    "Strata profile (ไม่บังคับ)": "Strata profile (optional)",
    "ชื่อ saved profile หรือ path ของ strata-*.json":
      "Saved profile name or path to strata-*.json",
    "ไม่พบ profile ของ Strata สำหรับโมเดลนี้":
      "No Strata profile found for this model",
    "Profile ใหม่จะถูกตรวจสอบหลังกดบันทึก":
      "The new profile will be validated after saving",
    "เว้นว่างเพื่อค้นหา run config ของ Strata อัตโนมัติหลังกดบันทึก":
      "Leave blank to auto-discover the Strata run config after saving",
    "บันทึก Strata profile แล้ว": "Saved Strata profile",
    "strata_profile ต้องเป็นข้อความ": "strata_profile must be a string",
    "strata_profile ต้องยาวไม่เกิน 1024 ตัวอักษร":
      "strata_profile must be at most 1024 characters",
    "strata_profile ต้องไม่มีอักขระควบคุมหรือขึ้นบรรทัดใหม่":
      "strata_profile must not contain control characters or newlines",
    "บันทึก backend เป็น llama-swap แล้ว — llama-swap โหลดโมเดลนี้ตามปกติ":
      "Backend saved as llama-swap — llama-swap loads this model as usual",
    "การโหลดโมเดล (llama-server / llama-swap)": "Model loading (llama-server / llama-swap)",
    "การโหลดโมเดล": "Model loading",
    "ตั้งค่า context, GPU layers, flash attention, KV cache ฯลฯ แยกต่อโมเดล — บันทึกแล้วระบบจะ resync config ของ llama-swap ให้ทันที (มีผลเมื่อโหลดโมเดลครั้งถัดไป ถ้าโหลดอยู่ให้ Unload แล้ว Load ใหม่)":
      "Configure context, GPU layers, flash attention, KV cache etc. per model — saving resyncs the llama-swap config immediately (applies on the next load; if loaded, Unload then Load again)",
    "ตัวเลือกโหลดขั้นสูง (batch / threads / jinja / mlock / flags เพิ่มเติม)":
      "Advanced load options (batch / threads / jinja / mlock / extra flags)",
    "ตัวเลือกขั้นสูง": "Advanced options",
    "ตัวเลือกโหลดขั้นสูง": "Advanced load options",
    "Strata ไม่รองรับสถาปัตยกรรมนี้": "Strata does not support this architecture",
    "Strata ไม่พร้อมใช้งาน": "Strata is not available",
    "ยังไม่ได้ติดตั้ง Strata": "Strata is not installed yet",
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
    "โมเดลที่โหลดแล้ว": "Loaded models",
    "ยังไม่มีโมเดลที่โหลดไว้": "No models loaded.",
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
    "API ดาวน์โหลดโมเดลเดิมถูกยกเลิกแล้ว — ใช้ Downloads (Hugging Face/URL) แทน":
      "The legacy model download API was retired — use Downloads (Hugging Face/URL) instead",
    "API ดาวน์โหลดโมเดลเดิมถูกยกเลิกแล้ว — ใช้ Downloads (Hugging Face/URL) หรือวางไฟล์ .gguf ใน ~/.local/share/arch-local-ai/models แล้วกด Resync":
      "The legacy model download API was retired — use Downloads (Hugging Face/URL) or place a .gguf in ~/.local/share/arch-local-ai/models and press Resync",
    "API แชท /api/v1/chat แบบเดิมถูกยกเลิกแล้ว — ใช้ POST /v1/chat/completions (OpenAI-compatible) แทน":
      "The legacy /api/v1/chat endpoint was retired — use POST /v1/chat/completions (OpenAI-compatible) instead",
    "API โมเดลแบบเดิมถูกยกเลิกแล้ว — llama-swap โหลด/unload โมเดลอัตโนมัติผ่าน /v1/chat/completions":
      "The legacy model API was retired — llama-swap loads/unloads models automatically through /v1/chat/completions",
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
    "ยังไม่มีผล benchmark — กด Run Benchmark ที่หน้าแชท": "No benchmark results yet — press Run Benchmark on the chat page",
    "ยังไม่มี UNET / Text Encoder / VAE / LoRA — อัปโหลดไฟล์หรือดาวน์โหลดด้วย URL ได้เลย": "No UNET / Text Encoder / VAE / LoRA yet — upload files or download via URL",
    "เคลียร์แล้ว": "Cleared",
    "ตรวจอุปกรณ์ RGB": "Check RGB devices",
    "บันทึกค่าโหลดแล้ว": "Load settings saved",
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
    "2FA ตอนติดตั้ง": "2FA at setup",
    "ผู้ใช้": "User",
    "ตั้งค่าความปลอดภัย": "Security settings",
    "รายการที่ติดตั้ง": "Installed components",
    "ตัวเลือกติดตั้ง": "Install options",
    "เริ่มติดตั้ง": "Base install",
    "ครบชุด": "Everything",
    "component เสริมทั้งหมดเป็น optional (ปิดไว้เป็นค่าเริ่มต้น) — รัน install.sh ซ้ำด้วย flag ที่ต้องการเพื่อเพิ่มได้โดยไม่ลบข้อมูลเดิม; OpenRGB ไม่ได้ติดตั้งจะซ่อนการ์ด RGB ในหน้าเว็บ และ Strata ใช้พอร์ตแยก (ค่าเริ่มต้น 8080) โดยไม่โหลดโมเดลอัตโนมัติ":
      "All extra components are optional (off by default) — rerun install.sh with the flags you want to add them without deleting existing data; when OpenRGB is not installed the RGB card is hidden in the UI, and Strata uses a separate port (default 8080) without loading models automatically",
    "ค่าที่รองรับ: --with-openwebui, --with-comfyui, --with-openrgb, --with-strata, --with-tailscale, --with-cloudflare และ --without-* เพื่อปิด":
      "Supported flags: --with-openwebui, --with-comfyui, --with-openrgb, --with-strata, --with-tailscale, --with-cloudflare and --without-* to disable",
    "ยังตั้งค่าไม่ครบ": "Setup incomplete",
    "ตั้งค่าครบแล้ว": "Setup complete",
    "ต้องทำ": "To do",
    "รอ": "Waiting",
    "ค้างอยู่": "Pending",
    "ยังไม่ได้สร้างบัญชีแอดมิน": "Admin account not created yet",
    "ผูกแอป Authenticator แล้ว": "Authenticator app linked",
    "ต้องสแกน QR และยืนยันรหัส 6 หลัก": "Scan the QR and verify the 6-digit code",
    "กำลังตั้งค่า 2FA — สแกน QR หรือข้ามได้": "Setting up 2FA — scan the QR or skip",
    "ไม่ได้เปิดใช้ (ไม่บังคับ) — เปิดภายหลังได้ที่หน้าตั้งค่าความปลอดภัย":
      "Not enabled (optional) — turn it on later in Security settings",
    "ต้องตั้งค่าหลังสร้างบัญชี": "Set up after creating the account",
    "ไม่บังคับ — จะเปิดตอนสร้างบัญชีหรือภายหลังก็ได้":
      "Optional — enable it during account creation or later",
    "จะทำหลังสร้างบัญชี": "Available after creating the account",
    "ยังไม่พร้อม": "Not ready",
    "ตั้งค่าให้ครบก่อนเข้าแดชบอร์ด": "Finish setup before opening the dashboard",
    "เข้าใช้งานแดชบอร์ดได้": "Dashboard is ready to use",
    "2FA เปิดอยู่": "2FA enabled",
    "ยังไม่เปิด 2FA": "2FA not enabled",
    "บังคับ": "Required",
    "ไม่บังคับ": "Optional",
    "ไม่บังคับ (ตัวเลือก)": "Optional",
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
    "แนบไฟล์": "Attach",
    "แนบรูป": "Image",
    "แก้ไข System Prompt": "Edit System Prompt",
    "คัดลอก Model ID": "Copy Model ID",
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
    "ถ้าอัปเดตผ่าน Web Terminal ให้รัน ./install.sh ใน tmux หรือ systemd-run และระบบจะเลื่อน restart Dashboard ไปเป็นขั้นตอนสุดท้าย; ระบบจะปฏิเสธการอัปเดตถ้ามี /var/lib/pacman/db.lck":
      "When updating from the Web Terminal, run ./install.sh inside tmux or systemd-run; the Dashboard restart is deferred to the final step, and updates are refused while /var/lib/pacman/db.lck exists",
    "ประวัติการอัปเดต / Rollback": "Update / rollback history",
    "สะอาด": "Clean",
    "พร้อม": "Ready",
    "ไม่ใช่ git": "Not a git repo",
    "ไม่ทราบ": "Unknown",
    "ล่าสุดแล้ว": "Up to date",
    "ยังไม่ทราบเวอร์ชัน — กดเช็คอัปเดต": "Version unknown — click Check for updates",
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
    "โหลดข้อมูล log ไม่สำเร็จ": "Cannot load log metadata",
    "กราฟการใช้ไฟรวม / GPU / CPU": "Total power chart / GPU / CPU",
    "ซ่อนปุ่ม/link และการ์ดตั้งค่า Open WebUI": "Hide Open WebUI buttons/links and the settings card",
    "สลับโมเดล": "Switch model",
    "ค่าที่รองรับ:": "Supported flags:",
    "และ": "and",
    "เพื่อปิด": "to disable",
    "พื้นที่ดิสก์รวมและขนาดข้อมูลแต่ละส่วน — ปุ่มเคลียร์จะลบเฉพาะแคช Python (": "Total disk space and per-area sizes — the clear button removes only Python cache (",
    "), ไฟล์": "), files",
    "ที่ค้างเกินกำหนด และไฟล์": "past retention and files",
    "เก่าใน state เท่านั้น (ไม่แตะโมเดล รูปภาพ presets หรือ API keys)": "stale in state only (models, images, presets and API keys are untouched)",
    "· พร้อมใช้งาน": "· ready",
    "Ollama ทำงานผ่าน socat bridge — ถ้าไม่ใช้สามารถข้ามได้": "Ollama runs through a socat bridge — you can skip it if you don't use Ollama",
    "โมเดลที่โหลดอยู่จะถูก unload และคืน VRAM ให้ระบบ": "Loaded models will be unloaded and VRAM returned to the system",
    "กำลัง unload โมเดลทั้งหมด…": "Unloading all models…",
    "· ตั้งค่าเอง": "· custom",
    "Extra flags ต้องไม่เกิน 2,000 ตัวอักษร และห้ามมีอักขระควบคุม": "Extra flags must be at most 2,000 characters and contain no control characters",
    "Context (ใช้ / สูงสุด)": "Context (used / max)",
    "สถานะค่าโหลด": "Load status",
    "ตั้งค่าเองบางค่า (override)": "Partially customized (override)",
    "ค่าเริ่มต้นของระบบ": "System defaults",
    "· บันทึกค่าโหลดใหม่แล้ว": "· new load settings saved",
    "คัดลอกโค้ดแล้ว": "Code copied",
    "(รูปภาพถูกตัดออกจากประวัติเพื่อประหยัดพื้นที่)": "(image omitted from history to save space)",
    "อ่านไฟล์ไม่สำเร็จ": "Cannot read file",
    "คัดลอกข้อความแล้ว": "Message copied",
    "หยุดคำตอบแล้ว — กด New chat อีกครั้งเพื่อเริ่มแชทใหม่": "Response stopped — press New chat again to start a new chat",
    "กำลังคิด…": "Thinking…",
    "เลือกโมเดลก่อน": "Select a model first",
    "อธิบายรูปที่แนบให้หน่อย": "Describe the attached image",
    "สรุปเนื้อหาไฟล์แนบให้หน่อย": "Summarize the attached file",
    "ไม่มีข้อความผู้ใช้ให้ส่ง": "No user message to send",
    "หยุด generation แล้ว": "Generation stopped",
    "ยังไม่มี request": "No request yet",
    "⏳ กำลัง benchmark…": "⏳ Running benchmark…",
    "คัดลอกแล้ว": "Copied!",
    "คัดลอกไม่สำเร็จ — เลือกข้อความแล้วกด Ctrl+C": "Copy failed — select the text and press Ctrl+C",
    "หมุนคีย์": "Rotate key",
    "คีย์เดิมเก็บแบบ hash เท่านั้น — สร้างคีย์ใหม่แทน": "The old key is stored only as a hash — create a new key instead",
    "ออกจากระบบบนอุปกรณ์นี้?": "Sign out on this device?",
    "ทุก API / key": "All APIs / keys",
    "key ที่เลือก": "selected key",
    "ยังไม่มีข้อมูลในช่วงนี้": "No data for this period yet",
    "ยังไม่มีคีย์ — สร้างด้านบนได้เลย": "No keys yet — create one above",
    "ค้นหาโมเดลภาพจาก Hugging Face": "Search Hugging Face for image models",
    "กรองเฉพาะไฟล์ .safetensors ระดับบนสุด • ดาวน์โหลดลง ComfyUI/models/checkpoints • SDXL fp16 ~7 GB": "Top-level .safetensors files only • downloads to ComfyUI/models/checkpoints • SDXL fp16 ~7 GB",
    "ค้นหา เช่น sdxl, pony, illustrious, juggernaut…": "Search, e.g. sdxl, pony, illustrious, juggernaut…",
    "ไฟล์โมเดลภาพ": "Image model files",
    "เลือก repo เพื่อดูไฟล์ .safetensors ที่ใช้ได้": "Pick a repo to see usable .safetensors files",
    "พิมพ์คำค้นก่อน": "Enter a search term first",
    "กำลังค้นหา…": "Searching…",
    "ไม่พบโมเดล GGUF ที่ตรงกับคำค้น": "No GGUF models match the search",
    "ดูไฟล์ .gguf": "View .gguf files",
    "กำลังโหลดรายการไฟล์…": "Loading file list…",
    "โหลดรายการไฟล์ไม่สำเร็จ": "Cannot load file list",
    "ไม่พบไฟล์ .gguf ใน repo นี้": "No .gguf files found in this repo",
    "split (หลายไฟล์)": "split (multiple files)",
    "★ แนะนำ (SDXL fp16)": "★ Recommended (SDXL fp16)",
    "★ Q4_K_M แนะนำ": "★ Q4_K_M recommended",
    "เทียบกับการ์ด RTX 3060 12 GB": "Compared with an RTX 3060 12 GB card",
    "split — ไม่รองรับ": "split — unsupported",
    "วาง URL ก่อน": "Paste a URL first",
    "URL ไม่มีชื่อไฟล์ — เลือกไฟล์จากรายการใน repo นั้น": "The URL has no file name — pick a file from that repo's list",
    "ไม่มีชื่อไฟล์ใน URL — เลือกไฟล์ .gguf จากรายการ": "No file name in the URL — pick a .gguf file from the list",
    "รอคิว": "Queued",
    "กำลังดาวน์โหลด": "Downloading",
    "หยุดชั่วคราว": "Paused",
    "ล้มเหลว": "Failed",
    "ทำต่อ": "Resume",
    "ลองใหม่": "Retry",
    "หยุดดาวน์โหลดแล้ว — กดทำต่อเพื่อ resume": "Download paused — press Resume to continue",
    "ยังไม่มีโมเดลภาพ — กด “ดาวน์โหลดโมเดลภาพ” เพื่อเพิ่ม": "No image models yet — press “Download image model” to add one",
    "เลือก repo โมเดลภาพด้านล่าง แล้วกดดาวน์โหลด — ไฟล์จะลง ComfyUI ทันที": "Pick an image model repo below and press Download — files go to ComfyUI right away",
    "— ยังไม่มีโมเดลภาพ —": "— no image models yet —",
    "เลือกไฟล์ก่อน": "Choose a file first",
    "อัปโหลดไม่สำเร็จ — การเชื่อมต่อขัดข้อง": "Upload failed — the connection was interrupted",
    "อัปโหลดไม่สำเร็จ": "Upload failed",
    "อัปโหลดไม่สำเร็จ — เครือข่ายขัดข้อง": "Upload failed — network error",
    "รออัปโหลดรูปต้นฉบับให้เสร็จก่อน แล้วค่อยกดสร้างรูป": "Wait for the source image upload to finish before generating",
    "ใส่ prompt ก่อน": "Enter a prompt first",
    "กำลังสร้าง…": "Generating…",
    "ComfyUI: กำลังสร้างรูป…": "ComfyUI: generating image…",
    "· แก้จากรูปต้นฉบับ": "· edited from source image",
    "ส่งคำสั่งหยุดไปที่ ComfyUI แล้ว": "Stop command sent to ComfyUI",
    "กำลังซิงก์…": "Syncing…",
    "Open WebUI หยุดอยู่ — กด Start Open WebUI ก่อน": "Open WebUI is stopped — press Start Open WebUI first",
    "ยังไม่มีข้อมูล power สำหรับช่วงนี้": "No power data for this period yet",
    "· ไม่มีข้อมูล": "· no data",
    "กำลังสแกน GGUF และอัปเดต config/registry ของ llama-swap…": "Scanning GGUF files and updating the llama-swap config/registry…",
    "ปิด auto-unload แล้ว": "Auto-unload disabled",
    "Export แล้ว": "Exported",
    "Export backup แล้ว — เก็บไฟล์ไว้ในที่ปลอดภัย": "Backup exported — keep the file somewhere safe",
    "Import backup นี้? ค่า presets / API keys / model settings ที่มีอยู่จะถูกเขียนทับ": "Import this backup? Existing presets / API keys / model settings will be overwritten",
    "Import แล้ว": "Imported",
    "Backup แล้ว": "Backed up",
    "Restore config จากไฟล์ .zip นี้? presets, per-model configs, idle/benchmarks จะถูกเขียนทับ และชื่อ API key จะถูกคืนให้คีย์เดิมที่ id ตรงกัน (คีย์เดิมยังใช้งานได้)": "Restore config from this .zip file?\n\npresets, per-model configs and idle/benchmarks will be overwritten, and API key names will be restored for existing keys with matching ids (existing keys keep working)",
    "Restore แล้ว": "Restored",
    "บันทึกการตั้งค่ารูปภาพ Open WebUI แล้ว": "Open WebUI image settings saved",
    "ไม่พบโมเดลภาพ": "No image models found",
    "ยังไม่ได้ติดตั้ง Ollama หรือ ComfyUI": "Ollama or ComfyUI is not installed",
    "ไม่มี service": "No service",
    "ตรวจสอบสถานะไม่ได้": "Cannot check status",
    "container หยุดอยู่ — กด Start Open WebUI": "Container is stopped — press Start Open WebUI",
    "ยังไม่ตั้งปิดตอนบูต": "Boot-off not configured",
    "เชื่อมต่อแล้ว — พิมพ์คำสั่งได้เลย (Ctrl+C หยุดโปรเซส, exit ออกจากเชลล์)": "Connected — type a command (Ctrl+C stops the process, exit leaves the shell)",
    "โหลดตัวแสดง Terminal ไม่สำเร็จ — ตรวจว่าไฟล์ /static/vendor/xterm.min.js โหลดได้": "Cannot load the Terminal UI — check that /static/vendor/xterm.min.js is reachable",
    "เปิด Terminal ได้สูงสุด 3 tab พร้อมกัน": "Up to 3 Terminal tabs can be open at once",
    "การเชื่อมต่อปิดลง — กดเชื่อมต่อเพื่อเปิดเชลล์ใหม่": "Connection closed — press Connect to open a new shell",
    "เชื่อมต่อ WebSocket ไม่สำเร็จ": "WebSocket connection failed",
    "ตัดการเชื่อมต่อแล้ว — กดเชื่อมต่อเพื่อเปิดเชลล์ใหม่": "Disconnected — press Connect to open a new shell",
    "ไม่มี tab ที่เปิดอยู่ — กด “＋ Tab ใหม่” เพื่อเปิดเชลล์": "No open tabs — press “+ New tab” to open a shell",
    "2FA: เปิดอยู่": "2FA: enabled",
    "เปิดอยู่ — ตอนเข้าสู่ระบบต้องกรอกรหัสจากแอป Authenticator (หรือรหัสกู้คืน) เพิ่มจากรหัสผ่าน": "Enabled — signing in requires a code from your authenticator app (or a recovery code) in addition to the password",
    "โหลดสถานะไม่สำเร็จ": "Cannot load status",
    "กรอกให้ครบทั้ง 3 ช่อง": "Fill in all 3 fields",
    "รหัสใหม่กับยืนยันไม่ตรงกัน": "New password and confirmation do not match",
    "เปลี่ยนรหัสเรียบร้อย — เซสชันอื่นถูกยกเลิกหมดแล้ว เครื่องนี้ยังเข้าใช้งานต่อได้ด้วยเซสชันใหม่": "Password changed — all other sessions were revoked; this machine continues with a fresh session",
    "เปลี่ยนรหัสผ่านเรียบร้อย": "Password changed",
    "กรอกรหัสผ่านปัจจุบันก่อน": "Enter the current password first",
    "เพิ่ม secret ในแอป Authenticator แล้วกรอกรหัส 6 หลักจากแอปที่ช่องด้านล่าง": "Add the secret to your authenticator app, then enter the 6-digit code below",
    "กรอกรหัส 6 หลักจากแอปก่อน": "Enter the 6-digit code from the app first",
    "เปิด 2FA เรียบร้อย — ครั้งต่อไปตอนเข้าสู่ระบบต้องใช้รหัสจากแอปด้วย เก็บรหัสกู้คืนไว้ก่อนออกจากหน้านี้": "2FA enabled — future sign-ins will also require an app code. Save the recovery codes before leaving this page",
    "เปิด 2FA เรียบร้อย": "2FA enabled",
    "เปิดอยู่": "Enabled",
    "เปิดอยู่ — ตอนเข้าสู่ระบบต้องกรอกรหัสจากแอป Authenticator (หรือรหัสกู้คืน) เพิ่มจากรหัสผ่าน": "Enabled",
    "กรอกรหัสผ่านและรหัส 2FA/กู้คืนก่อนปิด": "Enter your password and 2FA/recovery code before disabling",
    "ปิด 2FA? การเข้าสู่ระบบครั้งต่อไปจะใช้แค่รหัสผ่าน": "Disable 2FA? Future sign-ins will use only the password",
    "ปิด 2FA แล้ว": "2FA disabled",
    "โมเดลที่โหลดอยู่จะถูก unload และ VRAM ถูกคืน — คำขอถัดไปจะโหลดโมเดลใหม่": "Loaded models will be unloaded and VRAM freed — the next request loads the model again",
    "กำลัง restart llama-swap…": "Restarting llama-swap…",
    "llama-swap และโมเดลที่โหลดอยู่จะถูก restart — คำขอที่กำลังทำงานอาจถูกตัด": "llama-swap and loaded models will restart — in-flight requests may be cut off",
    "ไม่สามารถอ่านสถานะ repo ได้": "Cannot read repo status",
    "รอการตรวจสอบสถานะเสร็จก่อน": "Wait for the status check to finish",
    "ระบบจะ git fetch แล้ว merge --ff-only เข้า branch ปัจจุบัน พร้อมสร้าง backup tag และ snapshot ก่อนอัปเดต": "The system will git fetch, merge --ff-only into the current branch, and create a backup tag and snapshot before updating",
    "ไม่ restart": "Do not restart",
    "· restart llama-swap แล้ว": "· llama-swap restarted",
    "backup ล่าสุด": "latest backup",
    "(backup ล่าสุดจากประวัติ)": "(latest backup from history)",
    "ล้าง presets / idle / benchmarks / per-model overrides กลับค่าเริ่มต้น แล้ว resync และ restart llama-swap": "Reset presets / idle / benchmarks / per-model overrides to defaults, then resync and restart llama-swap",
    "ข้าม": "Skipped",
    "Reset AI เป็นค่าเริ่มต้นแล้ว": "AI settings reset to defaults",
    "ระบบจะส่งคำสั่งถอนการติดตั้ง llama-swap, dashboard และบริการเสริมตามตัวเลือก ภายใน 1.5 วินาที — การกระทำนี้ย้อนกลับยาก": "An uninstall command for llama-swap, the dashboard and selected optional services will be sent within 1.5 seconds — this is hard to undo",
    "(ค่าเริ่มต้น)": "(default)",
    "ภาษา: ไทย": "Language: Thai",
    "ล้าง usage ทั้งหมด?": "Clear all usage?",
    "ล้าง usage แล้ว": "Usage cleared",
    "คัดลอกรหัสกู้คืนแล้ว": "Recovery codes copied",
    "คัดลอกไม่สำเร็จ — เลือกข้อความแล้วกด Ctrl+C / ค้างเพื่อคัดลอก": "Copy failed — select the text and press Ctrl+C / long-press to copy",
    "ไม่สามารถกู้คืนได้": "This cannot be undone",
    "โมเดลภาพ": "Image model",
    "รอคำตอบเสร็จก่อนสลับแชท": "Wait for the response to finish before switching chats",
    "รอคำตอบเสร็จก่อนลบแชท": "Wait for the response to finish before deleting the chat",
    "รอคำตอบเสร็จก่อนล้างประวัติ": "Wait for the response to finish before clearing history",
    "รอคำตอบเสร็จก่อนแก้ข้อความ": "Wait for the response to finish before editing the message",
    "รอคำตอบเสร็จก่อนสร้างใหม่": "Wait for the response to finish before regenerating",
    "ต้องยืนยัน (confirm: true)": "confirmation required (confirm: true)",
    "ต้องขอ challenge token ก่อน (confirm endpoint)": "request a challenge token first (confirm endpoint)",
    "challenge ไม่ถูกต้องหรือหมดอายุ — ขอ challenge ใหม่": "Invalid or expired challenge — request a new one",
    "challenge หมดอายุ — ขอ challenge ใหม่": "Challenge expired — request a new one",
    "รหัสผ่านใหม่ต้องยาวอย่างน้อย 8 ตัวอักษร": "New password must be at least 8 characters",
    "รหัสใหม่ต้องไม่ซ้ำกับรหัสเดิม": "New password must differ from the current one",
    "ไม่พบโมเดลใน registry (ตรวจสอบชื่อหรือสแกน/resync)": "Model not found in the registry (check the name or run scan/resync)",
    "ค่าประมาณเกิน VRAM การ์ด — อาจต้องลด context หรือใช้ RAM ช่วย": "The estimate exceeds the card's VRAM — reduce context or enable RAM offload",
    "โมเดลนี้กำลังโหลดอยู่ — กด Unload ก่อนลบ": "This model is loaded — press Unload before deleting",
    "ไม่พบโมเดลนี้ใน registry ของ llama-swap": "This model is not in the llama-swap registry",
    "โมเดลนี้เป็น symlink ไปยัง Ollama blob (/var/lib/ollama) — ไม่ลบอัตโนมัติเพื่อความปลอดภัย": "This model is a symlink to an Ollama blob (/var/lib/ollama) — not deleted automatically for safety",
    "โมเดลนี้เป็น symlink — ระบบลบอัตโนมัติเฉพาะไฟล์ GGUF ปกติ (ไม่ลบ symlink หรือไฟล์เป้าหมาย)": "This model is a symlink — automatic deletion only applies to regular GGUF files (not symlinks or targets)",
    "ไม่พบไฟล์โมเดลบนดิสก์": "Model file not found on disk",
    "พาธเป็นโฟลเดอร์ — ไม่ลบโฟลเดอร์แบบ recursive": "The path is a directory — recursive folder deletion is not allowed",
    "ไฟล์โมเดลไม่ใช่ .gguf — ยกเลิก": "The model file is not a .gguf — cancelled",
    "พาธโมเดลอยู่นอกโฟลเดอร์โมเดลที่อนุญาต": "Model path is outside the allowed model folders",
    "presets.json ต้องมีรายการ presets": "presets.json must contain a presets list",
    "presets ในไฟล์ backup มากเกินกำหนด": "Too many presets in the backup file",
    "api-keys.json ต้องมีรายการ keys": "api-keys.json must contain a keys list",
    "settings.json ต้องเป็น object": "settings.json must be an object",
    "พอดี VRAM": "fits in VRAM",
    "ใช้ RAM ช่วย": "uses RAM offload",
    "ใหญ่เกิน 12GB": "larger than 12 GB",
    "repo ต้องอยู่ในรูป user/name": "repo must be in user/name form",
    "ไม่พบงานดาวน์โหลด": "Download job not found",
    "ไฟล์แบบแบ่งส่วน (sharded) ยังไม่รองรับ — เลือกไฟล์เดียว": "Sharded files are not supported yet — pick a single file",
    "ต้องเป็นไฟล์ .gguf และ path ปลอดภัย": "Must be a .gguf file with a safe path",
    "ไฟล์แบบแบ่งส่วน (split GGUF) ยังไม่รองรับ — เลือกไฟล์เดียว": "Split GGUF files are not supported yet — pick a single file",
    "URL ต้องขึ้นต้น http:// หรือ https://": "URL must start with http:// or https://",
    "URL ต้องชี้ไปที่ไฟล์โดยตรง (ลงท้ายด้วยชื่อไฟล์)": "URL must point directly to a file (ending with a file name)",
    "flash_attention ต้องเป็น on / off / auto": "flash_attention must be on / off / auto",
    "extra_flags ยาวเกินไปหรือมีอักขระควบคุม": "extra_flags is too long or contains control characters",
    "Strata ใช้ profile ของตัวเองและรันแยกพอร์ต — Dashboard ไม่โหลดโมเดลผ่าน llama-swap": "Strata uses its own profile and runs on a separate port — the Dashboard does not load models via llama-swap",
    "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata": "Strata is not installed — install it from the Components panel or run ./install.sh --with-strata",
    "backend ต้องเป็น llama-swap หรือ strata": "backend must be llama-swap or strata",
    "ชื่อไฟล์ไม่ถูกต้อง": "Invalid file name",
    "ไม่พบไฟล์นี้": "File not found",
    "ComfyUI กำลังสร้างรูปอยู่ — รอให้เสร็จก่อนลบ": "ComfyUI is generating an image — wait for it to finish before deleting",
    "ไม่พบรูปนี้ในแกลเลอรี": "Image not found in the gallery",
    "ต้องสิทธิ์ root สำหรับติดตั้งจริง — กรุณากรอกรหัส sudo หรือใช้โหมด dry-run": "Root privileges are required for a real install — enter the sudo password or use dry-run mode",
    "เปิด Terminal ได้สูงสุด 3 เซสชันพร้อมกัน": "Up to 3 Terminal sessions can be open at once",
    "ไม่สามารถรีสตาร์ต llama-swap ได้ — รัน sudo bash <repo>/install-llama-swap-root.sh เพื่อติดตั้ง system service + sudoers": "Cannot restart llama-swap — run sudo bash <repo>/install-llama-swap-root.sh to install the system service + sudoers",
    "เก็บ QR/secret นี้ให้ดี ระบบจะไม่แสดงซ้ำ": "Keep this QR/secret safe — it will not be shown again",
    "ไม่พบรูปต้นฉบับที่อัปโหลด — แนบรูปใหม่อีกครั้ง": "Uploaded source image not found — attach the image again",
    "มีโมเดลแชตโหลดอยู่ — ส่ง auto_unload=true เพื่อสลับโหลด (unload) ก่อนสร้างรูป": "A chat model is loaded — send auto_unload=true to unload it before generating images",
    "ต้องยืนยันก่อนติดตั้ง (confirm: true)": "Confirmation required before installing (confirm: true)",
    "ต้องยืนยันก่อนอัปเดต (confirm: true)": "Confirmation required before updating (confirm: true)",
    "โมเดลนี้ใช้ Strata backend — ไม่แตะ llama-swap; หยุด Strata ผ่าน CLI ของ Strata (strata runtime stop)": "This model uses the Strata backend — llama-swap is untouched; stop Strata via its CLI (strata runtime stop)",
    "ต้องยืนยันการอัปเดตด้วย confirm: true และพิมพ์ UPDATE": "Confirm the update with confirm: true and type UPDATE",
    "ต้องยืนยันการ rollback ด้วย confirm: true และพิมพ์ ROLLBACK": "Confirm the rollback with confirm: true and type ROLLBACK",
    "ยังไม่มีสิทธิ์สั่งรีบูตแบบไม่ต้องรหัสผ่าน — รัน sudo bash <repo>/install-llama-swap-root.sh เพื่อติดตั้ง /etc/sudoers.d/arch-ai-dashboard (อนุญาตเฉพาะ /usr/bin/systemctl reboot, restart llama-swap.service, llama-swap-sync)": "No passwordless reboot permission yet — run sudo bash <repo>/install-llama-swap-root.sh to install /etc/sudoers.d/arch-ai-dashboard (allows only /usr/bin/systemctl reboot, restart llama-swap.service, llama-swap-sync)",
    "ยังไม่มีสิทธิ์สั่งปิดเครื่องแบบไม่ต้องรหัสผ่าน — รัน installer (stage 05) หรือเพิ่ม /usr/bin/systemctl poweroff ใน /etc/sudoers.d/arch-ai-dashboard": "No passwordless power-off permission yet — run the installer (stage 05) or add /usr/bin/systemctl poweroff to /etc/sudoers.d/arch-ai-dashboard",
    "size ต้องอยู่ในรูปแบบ 1024x1024": "size must look like 1024x1024",

    /* --- Strata managed runtime / Part 6 --- */
    "กำลังเริ่ม...": "Starting...",
    "กำลังเริ่ม…": "Starting…",
    "กำลังหยุด...": "Stopping...",
    "กำลังหยุด…": "Stopping…",
    "หยุดแล้ว": "Stopped",
    "· หยุด Strata แล้ว": "· stopped Strata",
    "เริ่ม Strata ไม่สำเร็จ": "Failed to start Strata",
    "ข้ามการหยุด Strata": "Skipped stopping Strata",
    "Strata หยุดอยู่แล้ว": "Strata is already stopped",
    "ข้ามการหยุด Strata — กำลังรันโมเดลอื่นอยู่":
      "Skipped stopping Strata — another model is running",
    "Strata ที่รันอยู่เป็นโปรเซสภายนอก — Dashboard จะไม่หยุดให้":
      "Running Strata is an external process — the Dashboard will not stop it",
    "หยุด Strata ที่ Dashboard เริ่มไว้แล้ว — llama-swap ไม่ถูกแตะต้อง":
      "Stopped Strata started by the Dashboard — llama-swap was not touched",
    "หยุดโมเดลใน llama-swap ก่อนเริ่ม Strata ไม่สำเร็จ":
      "Failed to unload llama-swap models before starting Strata",
    "Dashboard กำลังปิด — ยกเลิกการเริ่ม Strata":
      "Dashboard is shutting down — cancelled starting Strata",
    "หยุด Strata เดิมไม่สำเร็จ": "Failed to stop the previous Strata",
    "ไม่พบพอร์ตว่างสำหรับ Strata": "No free port found for Strata",
    "โมเดลที่โหลดอยู่จะถูก unload และคืน VRAM ให้ระบบ — รวมถึงหยุด Strata ที่ Dashboard ดูแลอยู่ (Strata ภายนอกจะไม่ถูกหยุด)":
      "Loaded models will be unloaded and VRAM returned to the system — including stopping Dashboard-managed Strata (external Strata is left running)",

    /* --- Strata automatic provisioning --- */
    "ไม่พบไฟล์โมเดล GGUF ในเครื่องสำหรับสร้าง Strata run config":
      "No GGUF model file found on this machine to create a Strata run config",
    "วางไฟล์ GGUF ไว้ในโฟลเดอร์โมเดล หรือติดตั้งผ่าน Strata Setup/strata launch แล้วลองใหม่":
      "Place the GGUF file in a model folder, or install through Strata Setup/strata launch, then try again",
    "ไฟล์โมเดลนี้ไม่ใช่ build ที่ Strata รองรับครบถ้วน — ไม่ดาวน์โหลดหรือติดตั้งอัตโนมัติ":
      "This model file is not a complete build supported by Strata — no automatic download or install",
    "ใช้ไฟล์ GGUF ที่ตรงกับ build ที่ Strata เผยแพร่ หรือติดตั้งผ่าน Strata Setup/strata launch ด้วยตัวเอง":
      "Use a GGUF file matching a build published by Strata, or install it yourself through Strata Setup/strata launch",
    "ข้อมูล strata_provision ใน config ไม่ถูกต้อง — แก้ไขหรือลบออกแล้วลองใหม่":
      "Invalid strata_provision data in config — fix or remove it and try again",
    "ไฟล์โมเดลที่พบไม่ตรงกับ strata_provision ที่บันทึกไว้ — ตรวจสอบไฟล์หรือลบสูตรเดิม":
      "The discovered model file does not match the saved strata_provision — check the file or delete the old recipe",
    "ตรวจสอบไฟล์โมเดลด้วย Strata scan ไม่สำเร็จ — ลองใหม่ภายหลัง":
      "Strata scan failed to check the model file — try again later",
    "ระบุ strata_profile ไว้แล้ว — ข้ามการสร้าง run config อัตโนมัติ":
      "strata_profile is already set — skipped automatic run config creation",
    "สร้างโฟลเดอร์ติดตั้ง Strata ไม่สำเร็จ — ตรวจสอบสิทธิ์การเขียน":
      "Could not create the Strata install folder — check write permissions",
    "ติดตั้ง Strata ไม่ทันเวลา — ลองใหม่ภายหลัง":
      "Strata install timed out — try again later",
    "ติดตั้ง Strata แล้วแต่ไม่พบ run config ที่สร้างใหม่ — ตรวจสอบโฟลเดอร์ติดตั้งของ Strata":
      "Strata was installed but no new run config was found — check the Strata install folder",
    "ตรวจสอบ log ของ Strata Setup หรือรัน strata install ด้วยตัวเองแล้วลองใหม่":
      "Check the Strata Setup log or run strata install manually, then try again",
    "บันทึกข้อมูล strata_provision ไม่สำเร็จ — ตรวจสอบสิทธิ์โฟลเดอร์ state":
      "Could not save strata_provision data — check state folder permissions",
    "สร้าง Strata run config อัตโนมัติแล้ว": "Strata run config created automatically",
    "บันทึกสูตร strata_provision แล้ว": "strata_provision recipe saved",

    /* --- optional components uninstall + Strata flow UI --- */
    "ต้องสิทธิ์ root สำหรับจัดการคอมโพเนนต์จริง — กรุณากรอกรหัส sudo หรือใช้โหมด dry-run":
      "Root privileges are required to manage components for real — enter the sudo password or use dry-run mode",
    "ต้องยืนยันก่อนลบ (confirm: true)": "Confirmation required before removing (confirm: true)",
    "คอมโพเนนต์สำหรับสร้างรูปภาพ": "Image generation components",
    "บางคอมโพเนนต์ยังไม่ได้ติดตั้ง — ติดตั้งได้จากแผงคอมโพเนนต์เสริมในหน้าตั้งค่า":
      "Some components are not installed yet — install them from the Components page",
    "เปิดคอมโพเนนต์เสริม": "Open optional components",
    "ยังไม่ได้ติดตั้ง ComfyUI — ต้องใช้สำหรับสร้างรูปภาพ": "ComfyUI is not installed yet — required for image generation",
    "ติดตั้ง ComfyUI": "Install ComfyUI",
    "ยังไม่ได้ติดตั้ง Open WebUI — ใช้ซิงก์โมเดลภาพกับหน้าแชท Open WebUI":
      "Open WebUI is not installed yet — needed to sync image models with Open WebUI chat",
    "ติดตั้ง Open WebUI": "Install Open WebUI",
    "งานคอมโพเนนต์:": "Component job:",
    "กำลังโหลดสถานะ Strata…": "Loading Strata status…",
    "1 · ติดตั้ง Strata": "1 · Install Strata",
    "ยังไม่ได้ติดตั้ง Strata — ติดตั้งเพื่อใช้ backend แยกพอร์ต":
      "Strata is not installed yet — install it to use the separate-port backend",
    "ติดตั้ง Strata": "Install Strata",
    "2 · โหลดโมเดลผ่าน Strata": "2 · Load a model via Strata",
    "โหลดผ่าน Strata": "Load via Strata",
    "หยุด Strata": "Stop Strata",
    "ตั้ง backend เป็น Strata ให้โมเดลที่เลือกแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต — ไม่แตะ llama-swap":
      "Sets the selected model's backend to Strata and starts the server on a separate port — llama-swap is untouched",
    "ยังไม่ได้ติดตั้ง OpenRGB — ติดตั้งเพื่อควบคุมไฟ RGB": "OpenRGB is not installed yet — install it to control RGB lighting",
    "ติดตั้ง OpenRGB": "Install OpenRGB",
    "ติดตั้งคอมโพเนนต์": "Install components",
    "กำลังลบ…": "Removing…",
    "ลบไม่สำเร็จ": "Remove failed",
    "ปิด/ลบ service และแพ็กเกจ Ollama — ไฟล์โมเดลจะถูกเก็บไว้":
      "Stops/removes the Ollama service and package — model files are kept",
    "ลบ container open-webui — volume ข้อมูล open-webui จะถูกเก็บไว้":
      "Removes the open-webui container — the open-webui data volume is kept",
    "ปิด service และลบโฟลเดอร์ ComfyUI (COMFYUI_DIR) รวมถึง unit ของผู้ใช้":
      "Stops the service and removes the ComfyUI folder (COMFYUI_DIR) including the user unit",
    "ปิด service และลบแพ็กเกจ OpenRGB (การ์ด RGB จะถูกซ่อนในหน้าเว็บ)":
      "Stops the service and removes the OpenRGB package (the RGB card is hidden in the web UI)",
    "ลบ Strata CLI และโฟลเดอร์ข้อมูล/config ของ Strata — หยุดเฉพาะโปรเซสที่ Dashboard ดูแล":
      "Removes the Strata CLI and Strata data/config folders — stops only the process managed by the Dashboard",
    "โหมด dry-run: ตรวจสอบคำสั่งลบและแสดงผล โดยไม่เปลี่ยนเครื่อง":
      "Dry-run mode: checks the removal commands and shows output without changing the machine",
    "ถอนการติดตั้งคอมโพเนนต์นี้ออกจากเครื่อง": "Uninstalls this component from the machine",
    "ยังไม่มีโมเดลใน registry": "No models in the registry yet",
    "กำลังตรวจสอบสถานะ Strata…": "Checking Strata status…",
    "งานคอมโพเนนต์ไม่สำเร็จ": "Component job failed",
    "กำลังดำเนินการกับคอมโพเนนต์ Strata…": "Working on the Strata component…",
    "ติดตั้งแล้ว — เลือกโมเดลด้านล่างเพื่อโหลดผ่าน Strata":
      "Installed — pick a model below to load via Strata",
    "ต้องติดตั้ง Strata ก่อนจึงจะโหลดโมเดลผ่าน Strata ได้":
      "Install Strata first before loading a model via Strata",
    "Strata กำลังทำงานอยู่ — โมเดลพร้อมใช้งานผ่าน backend นี้":
      "Strata is running — the model is ready via this backend",
    "ตรวจพบ Strata ภายนอก — Dashboard จะไม่หยุดหรือแก้ไขโปรเซสนี้":
      "External Strata detected — the Dashboard will not stop or modify this process",
    "พร้อมโหลด — ระบบตั้ง backend เป็น Strata ให้โมเดลที่เลือกแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต":
      "Ready to load — sets the selected model's backend to Strata, then starts the separate-port server",
    "ยังไม่ได้ติดตั้ง Strata — กดติดตั้งก่อน": "Strata is not installed yet — press Install first",
    "เลือกโมเดลก่อนโหลดผ่าน Strata": "Select a model before loading via Strata",
    "หยุด Strata?": "Stop Strata?",
    "หยุดเฉพาะ Strata ที่ Dashboard ดูแลอยู่ — โมเดลใน llama-swap และ Strata ภายนอกจะไม่ถูกแตะ":
      "Stops only Strata managed by the Dashboard — llama-swap models and external Strata are untouched",
    "หยุด Strata แล้ว": "Strata stopped",
    "บันทึก backend เป็น Strata ไม่สำเร็จ": "Failed to save backend as Strata",
    "อัปเดตสถานะ Strata แล้ว": "Strata status updated",

    /* --- visual redesign shell / metrics / chat shortcuts --- */
    "โมเดลที่โหลดอยู่ใน llama-swap ขณะนี้ — ระบบคืน VRAM อัตโนมัติเมื่อสลับโมเดล":
      "Model currently loaded in llama-swap — VRAM is reclaimed automatically when switching models",
    "ทางลัดแชท": "Chat shortcuts",
    "เรียก llama.cpp (llama-swap) ผ่านแดชบอร์ดเพื่อวัด token, ความเร็ว, TTFT และเวลาโหลดโมเดลแบบเดียวกับ cloud provider — llama-swap ฟังที่พอร์ต 1234 (OpenAI-compatible) และแดชบอร์ดใช้เป็น backend; ระบบจะนับ usage ก็ต่อเมื่อ client เรียกผ่าน URL ด้านบนนี้เท่านั้น (native API เดิมถูกยกเลิกแล้ว)":
      "Calls llama.cpp (llama-swap) through the dashboard to measure tokens, speed, TTFT and model load time like a cloud provider — llama-swap listens on port 1234 (OpenAI-compatible) and the dashboard uses it as the backend; usage is only counted when clients call the URL above (the old native API was retired)",

    /* --- Strata model catalog / downloads --- */
    "กำลังโหลดแคตตาล็อกโมเดล Strata…": "Loading the Strata model catalog…",
    "งานดาวน์โหลด Strata": "Strata download job",
    "แคตตาล็อกโมเดล Strata — ดาวน์โหลดและติดตั้งผ่าน strata install โดยไม่ใช้ sudo • โมเดลที่ติดตั้งแล้วจะแสดงในตาราง Models ด้านบนและโหลดผ่าน Strata ได้":
      "Strata model catalog — download and install via strata install without sudo • installed models appear in the Models table above and can be loaded via Strata",
    "ดาวน์โหลดผ่าน ~/.local/bin/strata (ไม่ใช้ sudo) — เมื่อติดตั้งเสร็จ ระบบจะสร้าง run config ให้โมเดลปรากฏในตาราง Models และโหลดผ่าน Strata ได้ทันที":
      "Downloads via ~/.local/bin/strata (no sudo) — when finished, a run config is created so the model appears in the Models table and can be loaded via Strata right away",
    "เลือกโมเดล Strata เพื่อดาวน์โหลดและติดตั้งบนเครื่องนี้ — โมเดลที่ติดตั้งแล้วจะแสดงในตาราง Models ด้านบน":
      "Pick a Strata model to download and install on this machine — installed models appear in the Models table above",
    "ไม่สามารถแสดงแคตตาล็อกโมเดล Strata ได้": "Could not display the Strata model catalog",
    "ต้องติดตั้ง Strata ก่อนจึงจะดาวน์โหลดโมเดลได้": "Strata must be installed before downloading models",
    "ไม่พบโมเดลในแคตตาล็อก Strata": "No models found in the Strata catalog",
    "ไม่สามารถแสดงแคตตาล็อกโมเดลได้": "Could not display the model catalog",
    "ดาวน์โหลดโมเดลนี้": "Download this model",
    "เริ่มดาวน์โหลด": "Start download",
    "เริ่มดาวน์โหลดโมเดล Strata…": "Starting Strata model download…",
    "อัปเดตแคตตาล็อก Strata แล้ว": "Strata catalog updated",
    "ยกเลิกการดาวน์โหลดโมเดล Strata แล้ว": "Strata model download cancelled",
    "ติดตั้งเสร็จแล้ว แต่ไม่พบ run config ใหม่": "Install finished, but no new run config was found",
    "เตรียมดาวน์โหลดโมเดล Strata…": "Preparing Strata model download…",
    "กำลังยกเลิก…": "Cancelling…",
    "โมเดลนี้เป็นโมเดลของ Strata (strata-*.json) — ไม่สามารถลบผ่าน Dashboard ได้":
      "This is a Strata model (strata-*.json) — it cannot be deleted from the Dashboard",
    "โมเดล Strata นี้ติดตั้งอยู่แล้ว": "This Strata model is already installed",
    "ติดตั้งโมเดล Strata เสร็จแล้ว": "Strata model installed",
    "ต้องยืนยันก่อนดาวน์โหลดโมเดล Strata (confirm: true)":
      "Confirmation required before downloading a Strata model (confirm: true)",
    "ต้องระบุ family และ model ของ Strata": "Strata family and model are required",
    "family หรือ model ของ Strata ไม่ถูกต้อง": "Invalid Strata family or model",
    "มีงานดาวน์โหลด Strata กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน":
      "A Strata download job is running — wait for it to finish or cancel it first",
    "ไม่พบงานดาวน์โหลด Strata นี้": "Strata download job not found",
    "ไม่พบงานดาวน์โหลด Strata ที่กำลังทำงาน": "No active Strata download job found",
    "งานดาวน์โหลด Strata นี้จบแล้ว": "This Strata download job has already finished",

    /* --- concise copy refresh --- */
    "กดปุ่มเดียว — โหลดโมเดลและตั้ง Temperature อัตโนมัติ": "One click — loads the model and sets Temperature automatically",
    "Load ตั้งค่าการโหลด/ประมาณ VRAM • ปุ่ม sliders แก้ค่าต่อโมเดล • ลบได้เฉพาะไฟล์ GGUF ปกติ":
      "Load configures loading/VRAM estimate • sliders edit per-model settings • only plain GGUF files can be deleted",
    "แนบรูปต้นฉบับเพื่อแก้ด้วย img2img ตามค่า Denoise (ยิ่งต่ำยิ่งคงรูปเดิม)":
      "Attach a source image to edit with img2img at the Denoise value (lower keeps more of the original)",
    "เฉพาะไฟล์ .gguf • เช็คขนาดเทียบ VRAM 12 GB": "Only .gguf files • checks size against 12 GB VRAM",
    "แคตตาล็อก Strata — ติดตั้งผ่าน strata install (ไม่ใช้ sudo)": "Strata catalog — install via strata install (no sudo)",
    "ติดตั้งผ่าน ~/.local/bin/strata (ไม่ใช้ sudo) — พร้อมใช้ใน Models ทันที":
      "Installs via ~/.local/bin/strata (no sudo) — ready in Models right away",
    "วาง URL ไฟล์โมเดล — เลือกชนิดให้ตรงไฟล์": "Paste a model file URL — pick the matching type",
    "อัปเดตอัตโนมัติทุก 2 วินาที": "Updates automatically every 2 seconds",
    "ทำงานต่อแม้ปิดหน้าเว็บ • รองรับ resume (.part) • LLM → ~/.local/share/arch-local-ai/models/ • รูปภาพ → ComfyUI/models/":
      "Keeps running after you close the page • resume (.part) • LLM → ~/.local/share/arch-local-ai/models/ • images → ComfyUI/models/",
    "เชลล์ของเครื่องนี้ผ่านเว็บ — ต้องเข้าสู่ระบบ และเปิดได้สูงสุด 3 เซสชัน":
      "A web shell on this machine — sign-in required, up to 3 sessions",
    "เรียก llama-swap (OpenAI-compatible :1234) ผ่านแดชบอร์ดเพื่อวัด token, ความเร็ว, TTFT และเวลาโหลด — นับ usage เมื่อเรียกผ่าน URL ด้านบนเท่านั้น":
      "Calls llama-swap (OpenAI-compatible :1234) through the dashboard to measure tokens, speed, TTFT and load time — usage is counted only for calls to the URL above",
    "• native API เดิมถูกยกเลิก (410)": "• old native API was retired (410)",
    "component เสริมเป็น optional (ค่าเริ่มต้นปิด) — รัน install.sh ซ้ำด้วย flag ที่ต้องการเพื่อเพิ่มโดยไม่ลบข้อมูลเดิม":
      "Extra components are optional (off by default) — rerun install.sh with the flags you want to add them without deleting existing data",
    "เปลี่ยนแล้วเซสชันเดิมทุกเครื่องถูกยกเลิกทันที • รหัสใหม่เขียนลง":
      "Existing sessions on all devices are revoked immediately • the new password is written to",
    "เพิ่มบัญชีในแอป Authenticator ด้วย secret นี้ แล้วกรอกรหัส 6 หลัก:":
      "Add an account in your authenticator app with this secret, then enter the 6-digit code:",
    "• โหลดทีละโมเดลและคืน VRAM • config สร้างอัตโนมัติจาก GGUF (read-only)":
      "• loads one model at a time and frees VRAM • config is generated from GGUF automatically (read-only)",
    "Rescan สแกน": "Rescan scans",
    "แล้วอัปเดต config (ไม่แตะไฟล์โมเดล) • ต้องมี sudoers จาก install-llama-swap-root.sh":
      "then updates config (model files untouched) • requires sudoers from install-llama-swap-root.sh",
    "สำรอง presets, API keys, ค่าต่อโมเดล, idle และ benchmark เป็นไฟล์ .json":
      "Back up presets, API keys, per-model settings, idle and benchmarks as a .json file",
    "รวม presets, ชื่อ API key, per-model configs, idle/benchmarks และ gateway switches เป็น .zip เดียว (ไม่มี token/hash)":
      "Bundles presets, API key names, per-model configs, idle/benchmarks and gateway switches into one .zip (no tokens or hashes)",
    "Restore เขียนทับ presets/model settings/benchmarks — คีย์และ token เดิมไม่เปลี่ยน":
      "Restore overwrites presets/model settings/benchmarks — existing keys and tokens stay unchanged",
    "พื้นที่ดิสก์รวมและขนาดข้อมูล — ปุ่มเคลียร์ลบเฉพาะ": "Total disk usage — clear removes only",
    "ที่ค้าง,": "stale,",
    "เก่า (ไม่แตะโมเดล/รูปภาพ/presets/API keys)": "old (models/images/presets/API keys untouched)",
    "ปิด/รีบูตอย่างปลอดภัย — พิมพ์คำยืนยัน ติ๊กยืนยัน แล้วยืนยันในหน้าต่างอีกครั้ง • ต้องมี sudoers จาก installer":
      "Reboot or power off safely — type the confirmation word, tick the box, then confirm in the dialog again • requires the installer sudoers rules",
    "บันทึกแยกต่อโมเดลและเขียนลง config ของ llama-swap ก่อนโหลด (มีผลทุกช่องทางรวม API)":
      "Stored per model and written to the llama-swap config before loading (applies to every client, including API)",
    "llama-swap โหลดโมเดลอัตโนมัติเมื่อมี request แรก — บันทึกค่าก่อนโหลด (โหลดทีละโมเดลเพื่อคืน VRAM)":
      "llama-swap loads the model automatically on the first request — save before loading (one model at a time, VRAM freed on switch)",
    "ตั้งค่า context, GPU layers, flash, KV cache ต่อโมเดล — บันทึกแล้ว resync config ทันที":
      "Configure context, GPU layers, flash, KV cache per model — saving resyncs the config immediately",
    "key เสริมที่ไม่มีในฟอร์ม เช่น": "Extra keys not in the form, e.g.",
    "— ค่าในฟอร์มด้านบนมาก่อน": "— values in the form above take precedence",
    "โมเดลนี้มาจาก Strata โดยตรง — ใช้ backend strata เท่านั้น": "This model comes directly from Strata — use the strata backend only",
    "อ่านแคตตาล็อกโมเดล Strata ไม่สำเร็จ": "Could not read the Strata model catalog",

    /* --- MCP tab --- */
    "กำลังโหลดสถานะ MCP…": "Loading MCP status…",
    "MCP เป็น read-only API ภายใน Dashboard — ใช้ token แยกและรับเฉพาะจาก localhost หรือ Tailscale (ตามที่เปิดไว้) • ปิดได้ตลอดเวลาโดยไม่กระทบหน้าเว็บหลัก":
      "MCP is a read-only API inside the Dashboard — it uses a dedicated token and only accepts requests from localhost or Tailscale (when enabled) • you can turn it off at any time without affecting the main web UI",
    "เปิดใช้งาน MCP": "Enable MCP",
    "เปิดใช้งาน MCP (read-only API)": "Enable MCP (read-only API)",
    "อนุญาตคำขอจาก Tailscale": "Allow requests from Tailscale",
    "บันทึกการตั้งค่า MCP": "Save MCP settings",
    "บันทึกการตั้งค่า MCP แล้ว": "Saved MCP settings",
    "อัปเดตสถานะ MCP แล้ว": "MCP status refreshed",
    "คัดลอก config": "Copy config",
    "ตัวอย่าง config สำหรับ MCP client (Claude Desktop / Cursor / อื่น ๆ)":
      "Example config for MCP clients (Claude Desktop / Cursor / others)",
    "แสดง": "Show",
    "ปิดใช้งาน": "Disabled",

    /* --- Cloudflare optional component --- */
    "ตั้งค่า tunnel แล้ว": "Tunnel configured",
    "ยังไม่ได้ตั้งค่า tunnel": "Tunnel not configured",
    "tunnel ทำงานอยู่": "Tunnel running",
    "tunnel หยุดอยู่": "Tunnel stopped",
    "ปิด service และลบแพ็กเกจ cloudflared — ไฟล์ตั้งค่า/โทเคนใน /etc/cloudflared จะถูกเก็บไว้":
      "Stops the service and removes the cloudflared package — config/token in /etc/cloudflared are kept",
    "optional — ติดตั้งด้วย --with-cloudflare": "optional — install with --with-cloudflare",
    "วาง tunnel token": "Paste tunnel token",
    "บันทึก token": "Save token",
    "บันทึก Cloudflare tunnel token แล้ว": "Cloudflare tunnel token saved",
    "บันทึก Cloudflare tunnel token ไม่สำเร็จ": "Could not save Cloudflare tunnel token",
    "กรุณาวาง Cloudflare tunnel token": "Paste a Cloudflare tunnel token first",
    "ระบบจะเขียน /etc/cloudflared/token (0600) และ restart cloudflared.service":
      "Saves /etc/cloudflared/token (0600) and restarts cloudflared.service",
    "ต้องสิทธิ์ root สำหรับบันทึก Cloudflare tunnel token — กรุณากรอกรหัส sudo":
      "Root privileges are required to save the Cloudflare tunnel token — enter the sudo password",

    /* --- Tailscale tab / optional component --- */
    "กำลังโหลดสถานะ Tailscale…": "Loading Tailscale status…",
    "Tailscale เป็นคอมโพเนนต์เสริม (ไม่บังคับ) — ติดตั้งเพื่อเชื่อมต่อเครื่องนี้เข้ากับ tailnet แบบส่วนตัว":
      "Tailscale is an optional component — install it to connect this machine to your private tailnet",
    "Tailscale ยังไม่ได้ติดตั้งบนเครื่องนี้": "Tailscale is not installed on this machine",
    "ยังไม่ได้ติดตั้ง Tailscale": "Tailscale is not installed yet",
    "ติดตั้ง Tailscale": "Install Tailscale",
    "หรือรันด้วยมือ:": "Or run manually:",
    "(ต้องมี sudo)": "(requires sudo)",
    "สถานะการเชื่อมต่อ": "Connection status",
    "ตัดการเชื่อมต่อ (down)": "Disconnect (down)",
    "ออกจาก Tailscale (logout)": "Sign out of Tailscale (logout)",
    "ล็อกอิน / เชื่อมต่อ": "Log in / Connect",
    "เว้น auth key ว่าง: ระบบจะรัน": "Leave the auth key empty: the system runs",
    "แล้วแสดงลิงก์ล็อกอินให้เปิดในเบราว์เซอร์": "then shows a login link to open in your browser",
    "Auth key (ไม่บังคับ)": "Auth key (optional)",
    "tskey-auth-... (เว้นว่างเพื่อล็อกอินผ่านเบราว์เซอร์)": "tskey-auth-... (leave empty to log in via browser)",
    "Hostname (ไม่บังคับ)": "Hostname (optional)",
    "ค่าเริ่มต้น: ชื่อเครื่อง": "Default: machine hostname",
    "เปิด SSH (--ssh)": "Enable SSH (--ssh)",
    "รับ routes (--accept-routes)": "Accept routes (--accept-routes)",
    "เชื่อมต่อ / ล็อกอิน": "Connect / Log in",
    "ยกเลิกการล็อกอิน": "Cancel login",
    "เปิดลิงก์เพื่อล็อกอิน": "Open the link to log in",
    "เปิดลิงก์นี้ในเบราว์เซอร์แล้วลงชื่อเข้าใช้ Tailscale ระบบจะเชื่อมต่อให้อัตโนมัติ":
      "Open this link in your browser and sign in to Tailscale; the system will connect automatically",
    "คัดลอกลิงก์": "Copy link",
    "งาน Tailscale:": "Tailscale job:",
    "กำลังดำเนินการ…": "Working…",
    "กำลังล็อกอิน…": "Logging in…",
    "เชื่อมต่อแล้ว": "Connected",
    "ต้องล็อกอิน": "Login required",
    "อ่านสถานะไม่ได้": "Cannot read status",
    "ยังไม่เชื่อมต่อ": "Not connected",
    "เชื่อมต่อแล้ว (Running)": "Connected (Running)",
    "ต้องล็อกอิน (NeedsLogin)": "Login required (NeedsLogin)",
    "ตัดการเชื่อมต่อ (Stopped)": "Disconnected (Stopped)",
    "service หยุดอยู่": "service stopped",
    "เริ่มล็อกอิน Tailscale แล้ว": "Tailscale login started",
    "ยกเลิกการล็อกอิน Tailscale แล้ว": "Tailscale login cancelled",
    "อัปเดตสถานะ Tailscale แล้ว": "Tailscale status refreshed",
    "ออกจาก Tailscale แล้ว": "Signed out of Tailscale",
    "ตัดการเชื่อมต่อ Tailscale แล้ว": "Disconnected from Tailscale",
    "ออกจาก Tailscale (logout)?": "Sign out of Tailscale (logout)?",
    "ตัดการเชื่อมต่อ Tailscale?": "Disconnect Tailscale?",
    "ออกจาก tailnet และยกเลิกการเชื่อมต่อของเครื่องนี้ — ต้องล็อกอินใหม่จึงจะเชื่อมต่ออีกครั้ง":
      "Sign out of the tailnet and disconnect this machine — you must log in again to reconnect",
    "ตัดการเชื่อมต่อจาก tailnet ชั่วคราว — การตั้งค่าและคีย์ของเครื่องยังอยู่":
      "Temporarily disconnect from the tailnet — machine settings and keys are kept",
    "ระบบจะยกเลิกงานล็อกอินที่ค้างอยู่ก่อน (ถ้ามี)": "Any active login job will be cancelled first (if any)",
    "ปิด service และลบแพ็กเกจ Tailscale — สถานะเครื่องใน /var/lib/tailscale จะถูกเก็บไว้":
      "Stops the service and removes the Tailscale package — machine state in /var/lib/tailscale is kept",
    "ติดตั้งแล้ว (เชื่อมต่อแล้ว)": "Installed (connected)",
    "ติดตั้งแล้ว (ยังไม่เชื่อมต่อ)": "Installed (not connected)",
    "optional — ติดตั้งด้วย --with-tailscale หรือแท็บ Tailscale":
      "optional — install with --with-tailscale or the Tailscale tab",
    "สถานะ Tailscale อ่านไม่ได้": "Could not read Tailscale status",
    "ยังไม่ได้ติดตั้ง Tailscale — ติดตั้งก่อนในแท็บ Tailscale หรือรัน ./install.sh --with-tailscale":
      "Tailscale is not installed — install it in the Tailscale tab or run ./install.sh --with-tailscale",
    "auth key ไม่ถูกต้อง (ต้องไม่เกิน 512 ตัวอักษรและห้ามมีช่องว่าง)":
      "Invalid auth key (at most 512 characters and no whitespace)",
    "ชื่อโฮสต์ต้องเป็น a-z, 0-9, - ยาว 1-63 ตัว และเริ่มด้วยตัวอักษรหรือตัวเลข":
      "Hostname must use a-z, 0-9 and -, be 1-63 characters long, and start with a letter or digit",
    "มีการล็อกอิน Tailscale กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน":
      "A Tailscale login job is running — wait for it to finish or cancel it first",
    "ไม่มีงานล็อกอิน Tailscale": "No Tailscale login job",
    "งานล็อกอิน Tailscale นี้จบแล้ว": "This Tailscale login job has already finished",
    "ต้องสิทธิ์ root สำหรับสั่ง Tailscale — กรุณากรอกรหัส sudo หรือตั้ง operator ด้วย: sudo tailscale set --operator=$USER":
      "Root privileges are required to run Tailscale — enter the sudo password or configure the operator with: sudo tailscale set --operator=$USER",

    /* --- usability pass: navigation, palette, overview status --- */
    "ใช้งานหลัก": "Main",
    "จัดการข้อมูล": "Manage",
    "ดูแลระบบ": "System",
    "ไปที่หน้า…": "Go to…",
    "พิมพ์เพื่อค้นหาหน้าหรือคำสั่ง…": "Type to search pages or commands…",
    "เลื่อนเลือกรายการ": "Select",
    "เปิดรายการที่เลือก": "Open",
    "ปิดหน้าต่างนี้": "Close",
    "ไม่พบรายการที่ตรงกัน": "No matching items",
    "รีเฟรชข้อมูล": "Refresh data",
    "โหลดสถานะและรายการโมเดลใหม่": "Reload status and the model list",
    "ปลดโมเดลที่โหลดอยู่ทั้งหมด": "Unload every loaded model",
    "สลับธีม": "Switch theme",
    "สลับระหว่าง Minimal และ Classic": "Switch between Minimal and Classic",
    "สลับภาษา (TH/EN)": "Switch language (TH/EN)",
    "สลับระหว่างไทยและอังกฤษ": "Switch between Thai and English",
    "เปิดคอมโพเนนต์เสริม": "Open optional components",
    "จัดการ Ollama, Open WebUI, ComfyUI, Strata และอื่น ๆ": "Manage Ollama, Open WebUI, ComfyUI, Strata and more",
    "ดูสถานะเครื่อง สลับโมเดลด่วน และตรวจทรัพยากรแบบสด": "Machine status, quick model switch and live resources",
    "โหลด/ปลดโมเดล ตั้งค่า context และ GPU ก่อนใช้งาน": "Load/unload models and set context and GPU options before use",
    "ทดลองคุยกับโมเดลที่โหลดอยู่ พร้อมดูความเร็วแบบสด": "Chat with the loaded model and watch live speed",
    "สร้างรูปด้วย ComfyUI (SDXL/FLUX) และดูแกลเลอรี": "Generate images with ComfyUI (SDXL/FLUX) and browse the gallery",
    "ค้นหาและดาวน์โหลดโมเดลจาก Hugging Face หรือ URL": "Search and download models from Hugging Face or a URL",
    "จัดการ API key เปิด/ปิด gateway และดูสถิติการใช้งาน": "Manage API keys, toggle the gateway and view usage stats",
    "ดู log ของระบบ บริการ โมเดล และ API": "View system, service, model and API logs",
    "เปิด shell ของเครื่องผ่านเบราว์เซอร์ (สูงสุด 3 แท็บ)": "Open a shell on this machine in the browser (up to 3 tabs)",
    "เชื่อมต่อเครื่องเข้าเครือข่ายส่วนตัว (VPN) เพื่อเข้าถึงจากภายนอกอย่างปลอดภัย": "Join a private network (VPN) to reach this machine safely from outside",
    "ตรวจและติดตั้งคอมโพเนนต์ของระบบ AI": "Check and install the components of the AI stack",
    "ความปลอดภัย การอัปเดต สำรอง/กู้คืน และการปิด/รีบูตเครื่อง": "Security, updates, backup/restore and shutdown/reboot",
    "ระบบ AI ยังไม่พร้อมใช้งาน": "The AI system is not ready",
    "llama-swap ไม่ตอบสนอง — เปิดดู Log เพื่อหาสาเหตุ หรือรีสตาร์ตจากแท็บตั้งค่า": "llama-swap is not responding — check the logs for the cause, or restart it from Settings",
    "ดู Log": "View logs",
    "ทรัพยากรใกล้เต็ม": "Resources almost full",
    "พิจารณาคืน VRAM หรือลดขนาดโมเดลที่ใช้": "Consider freeing VRAM or using a smaller model",
    "พื้นที่ดิสก์เหลือน้อย — ลบโมเดลที่ไม่ใช้หรือเคลียร์แคชในแท็บตั้งค่า": "Disk space is low — delete unused models or clear the cache in Settings",
    "ไปที่ตั้งค่า": "Go to Settings",
    "ยังไม่มีโมเดลในเครื่อง": "No models on this machine yet",
    "ไปที่ดาวน์โหลดเพื่อค้นหาและโหลดไฟล์ GGUF ก่อน": "Go to Downloads to find and download a GGUF file first",
    "พร้อมใช้งาน — ยังไม่มีโมเดลที่โหลด": "Ready — no model loaded yet",
    "เลือกโมเดลจากส่วนสลับโมเดลด่วนด้านล่าง หรือส่งข้อความในแชทเพื่อให้โหลดอัตโนมัติ": "Pick a model in Quick switch below, or send a chat message to load one automatically",
    "เลือกโมเดลจากส่วนสลับโมเดลด่วนด้านล่าง หรือไปที่แท็บโมเดลแล้วกด Load": "Pick a model in Quick switch below, or open the Models tab and press Load",
    "ดิสก์ว่าง": "Disk free",
    "ซ่อนกราฟ": "Hide chart",
    "แสดงกราฟ": "Show chart",
    "สลับโมเดลด่วน": "Quick switch",
    "โมเดลที่ใช้อยู่": "Active model",
    "โมเดลในเครื่อง": "Models on disk",
    "โหลดอยู่ตอนนี้": "Loaded now",
    "โหลดอัตโนมัติ": "Auto-load",
    "ทำงานมาแล้ว": "Uptime",
    "หยุดการตอบ": "Stop generating",
    "โมเดลที่โหลดอยู่": "Loaded models",
    "รีเฟรช": "Refresh",
    "การใช้ไฟ": "Power usage",
    "ทรัพยากรเครื่องแบบสด": "Live machine resources",
    "ปลดโมเดลทั้งหมดและคืน VRAM": "Unload every model and free VRAM",
    "พิมพ์ข้อความ…": "Type a message…",

    /* --- API key copy / encrypted export-import --- */
    "คัดลอกคีย์ไม่สำเร็จ:": "Copy key failed:",
    "คีย์เก่าเก็บแค่ hash — ต้อง Rotate ก่อนจึงจะคัดลอกได้":
      "Legacy key stores only a hash — rotate it first to copy",
    "คีย์นี้เก็บแค่ hash (คีย์เก่าหรือ import จาก Backup .json) — ต้องกด “หมุนคีย์” สร้างคีย์ใหม่ก่อนจึงจะคัดลอกได้":
      "This key stores only a hash (legacy key or imported from Backup .json) — press “Rotate key” to create a new key before copying",
    "คัดลอก API key": "Copy API key",
    "คัดลอกอัตโนมัติไม่สำเร็จ — เลือกข้อความแล้วกด Ctrl+C หรือกดปุ่มคัดลอก":
      "Automatic copy failed — select the text and press Ctrl+C, or press Copy",
    "ปิดหน้าต่าง": "Close",
    "Rotate เพื่อสร้างคีย์ใหม่และเปิดให้คัดลอกได้ (คีย์เดิมเก็บแค่ hash)":
      "Rotate to create a new key that can be copied (the legacy key only has a hash)",
    "ยืนยันรหัสผ่านบัญชีผู้ดูแล": "Confirm admin account password",
    "ต้องยืนยันรหัสผ่านบัญชีผู้ดูแลก่อน Export API keys (ตรวจสอบฝั่งเซิร์ฟเวอร์)":
      "Confirm the admin account password before exporting API keys (verified server-side)",
    "รหัสผ่านบัญชีผู้ดูแล": "Admin account password",
    "ถัดไป": "Next",
    "ตั้งรหัสผ่านไฟล์สำรอง": "Set backup file password",
    "ไฟล์ Export จะถูกเข้ารหัสด้วย AES-256-GCM + PBKDF2 — ต้องกรอกรหัสผ่านนี้ตอน Import (ห้ามเว้นว่าง)":
      "The export file is encrypted with AES-256-GCM + PBKDF2 — enter this password when importing (cannot be blank)",
    "รหัสผ่านไฟล์": "File password",
    "ยืนยันรหัสผ่านไฟล์": "Confirm file password",
    "ย้อนกลับ": "Back",
    "Export ไฟล์เข้ารหัส": "Export encrypted file",
    "ต้องตั้งรหัสผ่านไฟล์ก่อน": "Set a file password first",
    "กรุณากรอกรหัสผ่านไฟล์": "Enter the file password",
    "กรุณากรอกรหัสผ่านบัญชีผู้ดูแล": "Enter the admin account password",
    "รหัสผ่านบัญชีผู้ดูแลไม่ถูกต้อง": "Incorrect admin account password",
    "รหัสผ่านไฟล์กับรหัสยืนยันไม่ตรงกัน": "File password and confirmation do not match",
    "ไฟล์สำรอง API keys ไม่ถูกต้อง": "Invalid API keys backup file",
    "รหัสผ่านไฟล์ไม่ถูกต้องหรือไฟล์เสียหาย": "Incorrect file password or corrupted file",
    "Export API keys แล้ว — เก็บไฟล์และรหัสผ่านไฟล์ไว้ให้ปลอดภัย":
      "API keys exported — keep the file and its password safe",
    "Export API keys ไม่สำเร็จ": "API keys export failed",
    "Import API keys ไม่สำเร็จ": "API keys import failed",
    "Import keys": "Import keys",
    "Export keys": "Export keys",
    "ตรวจสอบรหัสผ่านไม่สำเร็จ": "Password verification failed",
    "ค่า iterations ไม่ถูกต้อง": "Invalid iterations value",

    /* --- logs: hide polling --- */
    "ซ่อน polling GET": "Hide polling GET",
    "ซ่อน polling": "Hide polling GET",

    /* --- power settings / cost display --- */
    "ค่าไฟประมาณการ": "Estimated cost",
    "Idle / Inference": "Idle / Inference",
    "ตั้งค่าค่าไฟฟ้า / Power": "Power & electricity settings",
    "ใช้คำนวณพลังงานจริง (wall power = total / PSU efficiency) และค่าไฟประมาณการแยก Idle / Inference":
      "Used for real energy (wall power = total / PSU efficiency) and estimated cost split into Idle / Inference",
    "อัตราค่าไฟ (ต่อ kWh)": "Electricity rate (per kWh)",
    "สกุลเงิน": "Currency",
    "THB (บาท)": "THB (baht)",
    "PSU Efficiency 100% = คำนวณจากไฟที่การ์ด/CPU รายงานตรง ๆ • ถ้าใช้ PSU ประสิทธิภาพ ~85–90% ให้ใส่ค่าจริงเพื่อประมาณไฟที่ปลั๊ก":
      "PSU Efficiency 100% = use the power directly reported by GPU/CPU • if the PSU is ~85–90% efficient, enter it to estimate wall power",
    "บันทึกค่าค่าไฟฟ้าแล้ว": "Power settings saved",
    "บันทึกค่าค่าไฟฟ้าไม่สำเร็จ:": "Failed to save power settings:",
    "กรุณากรอกตัวเลขให้ถูกต้อง": "Enter valid numbers",
    "PSU Efficiency ต้องอยู่ระหว่าง 1–100%": "PSU Efficiency must be between 1 and 100%",
    "โหลดปัจจุบัน": "Current load",
    "ประมาณการต่อชั่วโมง": "Estimated per hour",
    "โหลดไม่ได้:": "Cannot load:",

    /* --- wording pass --- */
    "เปิดรายการ": "Open",
    "ปิดหน้าต่าง": "Close",
    "ต้องใช้คีย์": "key required",
    "ไม่ต้องใช้คีย์": "open access",
    "แชทเท่านั้น": "chat only",
    "ระบบ": "System",
    "ความปลอดภัย": "Security",
    "สำรองและกู้คืน": "Backup & Restore",
    "100% = ใช้ค่าที่ GPU/CPU รายงาน · ใส่ค่า PSU จริง (~85–90%) เพื่อประมาณไฟที่ปลั๊ก": "100% = GPU/CPU readings as is · enter your PSU rating (~85–90%) to estimate wall power",
    "อัปเดตผ่าน Web Terminal ให้รันใน tmux หรือ systemd-run · อัปเดตไม่ได้ขณะมี /var/lib/pacman/db.lck": "From the Web Terminal, run inside tmux or systemd-run · updates are blocked while /var/lib/pacman/db.lck exists",
    "ไฟล์ .json มี API key hash เก็บไว้ในเครื่องที่ไว้ใจได้เท่านั้น": "The .json file contains API key hashes. Keep it on a trusted machine.",
    "กู้คืนจะเขียนทับ preset และค่าโมเดล แต่คีย์กับ token ไม่เปลี่ยน": "Restoring overwrites presets and model settings. Keys and tokens stay.",
    "ถอน llama-swap, แดชบอร์ด และส่วนเสริมตามที่เลือก (พิมพ์ DELETE AI เพื่อยืนยัน)": "Uninstalls llama-swap, the dashboard and selected extras (type DELETE AI to confirm)",
    "ตัวอย่าง config สำหรับ MCP client": "Sample MCP client config",
    "เมนูหลัก": "Main",
    "จัดการ": "Manage",
    "ระบบ": "System",
    "API และการใช้งาน": "API & Usage",
    "เลื่อน": "Move",
    "เปิดมาแล้ว": "Uptime",
    "สถานะเครื่องตอนนี้": "Live system stats",
    "ค่าไฟโดยประมาณ": "Estimated cost",
    "VRAM ที่คาดว่าจะใช้": "Estimated VRAM",
    "RAM ที่คาดว่าจะใช้": "Estimated system RAM",
    "ส่วนที่ย้ายไป CPU + KV cache": "CPU offload + KV cache",
    "ตรวจอีกครั้ง": "Recheck",
    "ตรวจอัปเดต": "Check for updates",
    "สถานะ repo": "Repo state",
    "พลาดติดกัน": "Failed in a row",
    "ปกติล่าสุด": "Last healthy",
    "ล้างแคชและไฟล์ชั่วคราว": "Clear cache & temp files",
    "ใช้เป็นปุ่มคืน VRAM": "Use as a “Free VRAM” button",
    "โหลดโมเดล Embedding ด้วย": "Also load the embedding model",
    "การตอบในแชท (เฉพาะแดชบอร์ด)": "Chat response settings (dashboard only)",
    "ค่าอื่น ๆ เฉพาะโมเดล (JSON)": "Other model-specific settings (JSON)",
    "ล้างค่าการตอบ": "Clear response settings",
    "จะถูกลบ": "Will be removed",
    "จะเก็บไว้": "Will be kept",
    "ลบ AI ออกจากเครื่อง": "Remove AI from this machine",
    "ตัวเลือก": "Options",
    "ซ่อนตัวเลือก": "Hide options",
    "ไม่มีไฟล์ที่ต้องจับคู่": "Nothing to pair",
    "รีเฟรช": "Refresh",
    "คัดลอก": "Copy",
    "ยกเลิก": "Cancel",
    "ยืนยัน": "Confirm",
    "โมเดล": "Models",
    "เฉพาะที่โหลดอยู่": "loaded only",
    "ชนิด": "Type",
    "ขนาด": "Size",
    "ชื่อ": "Name",
    "ใช้ล่าสุด": "Last used",
    "เวลา": "Time",
    "สร้างคีย์": "Create key",
    "ส่งออกคีย์": "Export keys",
    "นำเข้าคีย์": "Import keys",
    "ต้องใช้ API key": "Require API key",
    "เปิดใช้งาน": "Enabled",
    "การใช้งาน": "Usage",
    "วันนี้": "Today",
    "7 วัน": "7 days",
    "30 วัน": "30 days",
    "ทั้งหมด": "All",
    "แชทใหม่": "New chat",
    "โหลดโมเดล": "Load model",
    "โหลดเลย": "Load now",
    "ใช้ไป": "Used",
    "ว่าง": "Free",
    "ทดสอบความเร็ว": "Run Benchmark",
    "คลังรูป": "Image Library",
    "คำขอล่าสุด": "Recent requests",
    "แยกตามโมเดล": "By model",
    "ล้าง": "Clear",
    "ตอนนี้": "Now",
    "ชั่วโมง": "Hour",
    "วัน": "Day",
    "สัปดาห์": "Week",
    "เดือน": "Month",
    "ปี": "Year",
    "รวม": "Total",
    "ไฟล์เสริมที่ยังไม่จับคู่": "Missing / Orphan Companions",
    "ยังไม่มีโมเดลที่โหลดไว้": "No models loaded.",
    "ไม่พบโมเดล": "No models match.",
    "ตกลง": "OK",
    "· ซ่อน polling GET": "· polling GET hidden",
    "฿": "฿",
    "ทั่วไป": "General",
    "ระบบ & อัปเดต": "System & updates",
    "ความปลอดภัย & สำรองข้อมูล": "Security & backup",
    "โซนอันตราย": "Danger zone",
    "หมวดการตั้งค่า": "Settings sections",
    "12 / หน้า": "12 / page",
    "24 / หน้า": "24 / page",
    "48 / หน้า": "48 / page",
    "96 / หน้า": "96 / page",
    "ไฟล์ .strata": ".strata files",
    "ยังไม่มีไฟล์ .strata": "No .strata files yet",
    "https://huggingface.co/user/repo/resolve/main/model-Q4_K_M.gguf หรือ .strata": "https://huggingface.co/user/repo/resolve/main/model-Q4_K_M.gguf or .strata",
    "อัปเดตนี้มีการเปลี่ยนแปลงระดับระบบ แนะนำให้รัน ./install.sh": "This update changes system files. Run ./install.sh.",
    "คัดลอกคำสั่ง": "Copy command",
    "ทำเครื่องหมายว่าติดตั้งแล้ว": "Mark as installed",
    "เป้าหมาย Rollback (tag / commit)": "Rollback target (tag / commit)",
    "Restart Dashboard หลังอัปเดต / rollback": "Restart Dashboard after update / rollback",
    "รีสตาร์ตแดชบอร์ด": "Restart dashboard",
    "ความปลอดภัย (รหัสผ่าน & 2FA)": "Security (password & 2FA)",
    "ข้อมูลเซสชัน / Single Admin": "Session info / single admin",
    "ข้อมูลแดชบอร์ด (.json)": "Dashboard data (.json)",
    "ไฟล์ config (.zip)": "Config files (.zip)",
    "เทียบกับ VRAM ที่ใช้ได้": "Compared with available VRAM",
  };

  /* ------------------------------------------------------------------------
     Pattern rules for text assembled at runtime. Applied in order.
     Each entry: [RegExp, replacement function].
     ---------------------------------------------------------------------- */
  var RULES = [
    [/^(\d+) คีย์ · (ต้องใช้คีย์|ไม่ต้องใช้คีย์)$/,
      function (m) { return m[1] + (m[1] === "1" ? " key · " : " keys · ") + (m[2] === "ต้องใช้คีย์" ? "key required" : "open access"); }],
    /* --- PLE / MTP support line --- */
    [/^PLE: (.+) · MTP: (.+)$/,
      function (m) { return "PLE: " + trPart(m[1]) + " · MTP: " + trPart(m[2]); }],
    /* --- sidebar tab tooltips with a shortcut hint --- */
    [/^(.+) \(g ([a-z])\)$/,
      function (m) { return trPart(m[1]) + " (g " + m[2] + ")"; }],
    /* --- Strata catalog / download UI --- */
    [/^โหลดรายการไฟล์ repo ไม่สำเร็จ: (.+)$/,
      function (m) { return "Could not load repo file list: " + trPart(m[1]); }],
    [/^\[error\] (.+)$/,
      function (m) { return "[error] " + trPart(m[1]); }],
    [/^\[warning\] (.+)$/,
      function (m) { return "[warning] " + trPart(m[1]); }],
    [/^ดาวน์โหลด (.+?)\?$/,
      function (m) { return "Download " + trPart(m[1]) + "?"; }],
    [/^จะดาวน์โหลดโมเดล Strata \((.+?)\) ขนาด (.+?) ไปยังเครื่องนี้$/,
      function (m) { return "Will download the Strata model (" + trPart(m[1]) + "), size " + m[2] + ", to this machine"; }],
    [/^ว่าง (.+) · ต้องใช้ (.+) · เหลือ ~(.+) ติดตั้งผ่าน ~\/\.local\/bin\/strata \(ไม่ใช้ sudo\) — พร้อมใช้ใน Models ทันที$/,
      function (m) {
        return "Free " + m[1] + " · needs " + m[2] + " · about " + m[3] +
          " left — installs via ~/.local/bin/strata (no sudo) — ready in Models right away";
      }],
    [/^ต้องใช้ (.+) ติดตั้งผ่าน ~\/\.local\/bin\/strata \(ไม่ใช้ sudo\) — พร้อมใช้ใน Models ทันที$/,
      function (m) {
        return "Needs " + m[1] +
          " — installs via ~/.local/bin/strata (no sudo) — ready in Models right away";
      }],
    [/^(\d+) โมเดล · ติดตั้งแล้ว (\d+)$/,
      function (m) { return m[1] + " models · " + m[2] + " installed"; }],
    [/^พื้นที่ว่าง (.+)$/,
      function (m) { return "Free space " + m[1]; }],
    [/^พื้นที่ดิสก์ไม่พอ — ต้องใช้ (.+) แต่เหลือ (.+)$/,
      function (m) { return "Not enough disk space — needs " + m[1] + " but only " + m[2] + " free"; }],
    [/^⚠ พื้นที่ดิสก์ไม่พอ — ต้องใช้ (.+) แต่เหลือ (.+)$/,
      function (m) { return "⚠ Not enough disk space — needs " + m[1] + " but only " + m[2] + " free"; }],
    [/^พื้นที่ดิสก์ไม่พอ \(ต้องใช้ (.+) · เหลือ (.+)\)$/,
      function (m) { return "Not enough disk space (needs " + m[1] + " · " + m[2] + " free)"; }],
    [/^ต้องใช้พื้นที่ประมาณ (.+)$/,
      function (m) { return "Needs about " + m[1] + " of disk space"; }],
    [/^พื้นที่ดิสก์ไม่พอสำหรับดาวน์โหลดโมเดลนี้ — ต้องใช้ (.+?) GB แต่เหลือ (.+?) GB$/,
      function (m) { return "Not enough disk space to download this model — needs " + m[1] + " GB but only " + m[2] + " GB free"; }],
    [/^พื้นที่ดิสก์ไม่พอสำหรับดาวน์โหลดโมเดลนี้ — ต้องใช้ (.+?) แต่เหลือ (.+?)$/,
      function (m) { return "Not enough disk space to download this model — needs " + m[1] + " but only " + m[2] + " free"; }],
    [/^ติดตั้งโมเดล Strata เสร็จแล้ว: (.+)$/,
      function (m) { return "Strata model installed: " + trPart(m[1]); }],
    [/^ดาวน์โหลดโมเดล Strata ไม่สำเร็จ: (.*)$/,
      function (m) { return "Strata model download failed: " + trPart(m[1]); }],
    [/^เริ่มดาวน์โหลด Strata ไม่สำเร็จ: (.*)$/,
      function (m) { return "Could not start Strata download: " + trPart(m[1]); }],
    [/^ยกเลิกไม่สำเร็จ: (.*)$/,
      function (m) { return "Cancel failed: " + trPart(m[1]); }],
    [/^รีเฟรชแคตตาล็อก Strata ไม่สำเร็จ: (.*)$/,
      function (m) { return "Could not refresh Strata catalog: " + trPart(m[1]); }],
    [/^โหลดแคตตาล็อก Strata ไม่สำเร็จ: (.*)$/,
      function (m) { return "Could not load Strata catalog: " + trPart(m[1]); }],
    [/^อ่านแคตตาล็อกโมเดล Strata ไม่สำเร็จ: (.*)$/,
      function (m) { return "Could not read the Strata model catalog: " + trPart(m[1]); }],
    [/^ไม่พบโมเดลในแคตตาล็อก Strata: (.*)$/,
      function (m) { return "Strata model not found in catalog: " + trPart(m[1]); }],
    [/^ดาวน์โหลดโมเดล Strata เกินเวลาที่กำหนด \((.+?) วินาที\)$/,
      function (m) { return "Strata model download timed out after " + m[1] + " seconds"; }],
    [/^งานดาวน์โหลด Strata ล้มเหลว: (.*)$/,
      function (m) { return "Strata download job failed: " + trPart(m[1]); }],
    [/^ติดตั้งโมเดล Strata ไม่สำเร็จ \(exit (-?\d+)\)$/,
      function (m) { return "Failed to install the Strata model (exit " + m[1] + ")"; }],

    /* --- component uninstall / Strata flow UI --- */
    [/^ลบ (.+?)\?$/, function (m) { return "Remove " + trPart(m[1]) + "?"; }],
    [/^เริ่มลบ (.+?)( \(dry-run\))?…$/,
      function (m) { return "Starting removal of " + trPart(m[1]) + (m[2] || "") + "…"; }],
    [/^เริ่มลบไม่สำเร็จ: (.+)$/, function (m) { return "Cannot start removal: " + trPart(m[1]); }],
    [/^บันทึก backend เป็น Strata ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to save backend as Strata: " + trPart(m[1]); }],
    [/^โหลด (.+?) ผ่าน Strata แล้ว(.*)$/,
      function (m) { return "Loaded " + trPart(m[1]) + " via Strata" + trPart(m[2]); }],
    [/^โหลดผ่าน Strata ไม่สำเร็จ: (.+)$/,
      function (m) { return "Cannot load via Strata: " + trPart(m[1]); }],
    [/^หยุด Strata ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to stop Strata: " + trPart(m[1]); }],
    [/^รีเฟรชสถานะคอมโพเนนต์ไม่สำเร็จ: (.+)$/,
      function (m) { return "Cannot refresh component status: " + trPart(m[1]); }],

    /* --- Strata profile resolution / run config errors --- */
    [/^ค้นหา run config ใน: (.+)$/,
      function (m) { return "Run config search folders: " + trPart(m[1]); }],
    [/^บันทึก Strata profile แล้ว แต่ยังใช้ไม่ได้: (.+)$/,
      function (m) { return "Saved Strata profile, but it is not usable yet: " + trPart(m[1]); }],
    [/^บันทึก Strata profile แล้ว(.*)$/,
      function (m) { return "Saved Strata profile" + trPart(m[1]); }],
    [/^Strata profile ยังใช้ไม่ได้: (.+)$/,
      function (m) { return "Strata profile is not usable yet: " + trPart(m[1]); }],
    [/^run config ของ Strata ไม่ถูกต้อง: (.+?) — ต้องมี exe, tokenizer และ args เป็นรายการข้อความ$/,
      function (m) { return "Invalid Strata run config: " + trPart(m[1]) + " — it must define exe, tokenizer and args as a list of strings"; }],
    [/^ไม่พบไฟล์ run config ของ Strata: (.+?) — ตรวจสอบ path หรือสร้างด้วย Strata Setup\/strata launch$/,
      function (m) { return "Strata run config file not found: " + trPart(m[1]) + " — check the path or create it with Strata Setup/strata launch"; }],
    [/^profile Strata ไม่ถูกต้อง: (.+?) — ตรวจสอบ schema_version, id, source_config และ overrides แล้วลองใหม่$/,
      function (m) { return "Invalid Strata profile: " + trPart(m[1]) + " — check schema_version, id, source_config and overrides, then try again"; }],
    [/^พบ run config ของ Strata หลายรายการที่ตรงกับ (.+?): (.+) — ระบุ strata_profile ให้ชัดเจน$/,
      function (m) { return "Multiple Strata run configs match " + trPart(m[1]) + ": " + trPart(m[2]) + " — specify strata_profile explicitly"; }],
    [/^ไม่พบ profile หรือ run config ของ Strata ชื่อ (.+?) — ตรวจสอบชื่อหรือระบุ path ของ strata-\*\.json$/,
      function (m) { return "Strata profile or run config not found: " + trPart(m[1]) + " — check the name or specify the path to strata-*.json"; }],
    [/^ไม่พบ run config ของ Strata \(strata-\*\.json\) สำหรับโมเดล (.+?) — ค้นหาใน: (.+?); เปิด Strata Setup\/strata launch เพื่อสร้าง profile หรือระบุ strata_profile$/,
      function (m) { return "No Strata run config (strata-*.json) found for model " + trPart(m[1]) + " — searched: " + trPart(m[2]) + "; open Strata Setup/strata launch to create a profile or specify strata_profile"; }],

    /* --- Part 6: Dashboard-managed Strata runtime --- */
    [/^กำลังเริ่ม Strata สำหรับ (.+?) — หยุดโมเดลใน llama-swap ก่อนแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต$/,
      function (m) { return "Starting Strata for " + m[1] + " — unloading llama-swap first, then starting on a separate port"; }],
    [/^กำลังเริ่มโหลด (.+?) ผ่าน llama-swap$/,
      function (m) { return "Starting to load " + m[1] + " via llama-swap"; }],
    [/^หยุด Strata แล้ว · (.+)$/,
      function (m) { return "Stopped Strata · " + trPart(m[1]); }],
    [/^Unloaded (.+?) · หยุด Strata แล้ว$/,
      function (m) { return "Unloaded " + m[1] + " · stopped Strata"; }],
    [/^Chat error: (.+)$/,
      function (m) { return "Chat error: " + trPart(m[1]); }],
    [/^Load failed: (.+)$/,
      function (m) { return "Load failed: " + trPart(m[1]); }],
    [/^Unload failed: (.+)$/,
      function (m) { return "Unload failed: " + trPart(m[1]); }],
    [/^Strata ออกก่อนพร้อมใช้งาน \(code (.+?)\)$/,
      function (m) { return "Strata exited before becoming ready (code " + m[1] + ")"; }],
    [/^Strata หยุดทำงานกะทันหัน \(code (.+?)\)$/,
      function (m) { return "Strata stopped unexpectedly (code " + m[1] + ")"; }],
    [/^พอร์ต (.+?) ถูกใช้อยู่ — ใช้พอร์ต (.+?) แทน$/,
      function (m) { return "Port " + m[1] + " is in use — using port " + m[2] + " instead"; }],
    [/^ไม่พบพอร์ตว่างสำหรับ Strata ตั้งแต่ (.+?) \(สแกน (.+?) พอร์ต\) — ปิดโปรแกรมที่ใช้พอร์ตหรือตั้ง strata_port ใหม่$/,
      function (m) { return "No free port for Strata starting at " + m[1] + " (scanned " + m[2] + " ports) — close the app using the port or set a new strata_port"; }],
    [/^หยุดโมเดลใน llama-swap ก่อนเริ่ม Strata ไม่สำเร็จ \(HTTP (\d+)\)(.*)$/,
      function (m) { return "Failed to unload llama-swap models before starting Strata (HTTP " + m[1] + ")" + trPart(m[2]); }],
    [/^เริ่ม Strata ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to start Strata: " + trPart(m[1]); }],
    [/^Strata เริ่มไม่ทันเวลา \((.+?) วิ\)$/,
      function (m) { return "Strata did not start in time (" + m[1] + "s)"; }],
    [/^ติดตั้ง Strata ไม่สำเร็จ \(exit (.+?)\)$/,
      function (m) { return "Strata install failed (exit " + m[1] + ")"; }],

    /* --- action verbs / component jobs (before generic rules) --- */
    [/^กำลัง (Start|Stop|Restart) ComfyUI…$/, function (m) {
      var v = m[1];
      return (v === "Start" ? "Starting" : v === "Stop" ? "Stopping" : "Restarting") + " ComfyUI…";
    }],
    [/^ComfyUI (Start|Stop|Restart) สำเร็จ(.*)$/, function (m) {
      var v = m[1];
      var past = v === "Start" ? "started" : v === "Stop" ? "stopped" : "restarted";
      return "ComfyUI " + past + trPart(m[2]);
    }],
    [/^ComfyUI (Start|Stop|Restart) ไม่สำเร็จ: (.*)$/, function (m) {
      return "ComfyUI " + m[1].toLowerCase() + " failed: " + trPart(m[2]);
    }],
    [/^ComfyUI (Start|Stop|Restart) ไม่สำเร็จ$/, function (m) {
      return "ComfyUI " + m[1].toLowerCase() + " failed";
    }],
    [/^อัปเดต (.+?) เสร็จ( \(dry-run\))?$/,
      function (m) { return trPart(m[1]) + " updated" + (m[2] || ""); }],
    [/^อัปเดต (.+?) ไม่สำเร็จ: (.*)$/,
      function (m) { return trPart(m[1]) + " update failed: " + trPart(m[2]); }],
    [/^อัปเดต (.+?) ไม่สำเร็จ$/,
      function (m) { return trPart(m[1]) + " update failed"; }],
    [/^ติดตั้ง (.+?) เสร็จ( \(dry-run\))?$/,
      function (m) { return trPart(m[1]) + " installed" + (m[2] || ""); }],
    [/^ติดตั้ง (.+?) ไม่สำเร็จ: (.*)$/,
      function (m) { return trPart(m[1]) + " install failed: " + trPart(m[2]); }],
    [/^ติดตั้ง (.+?) ไม่สำเร็จ$/,
      function (m) { return trPart(m[1]) + " install failed"; }],
    [/^Unload ไม่สำเร็จ: (.*)$/, function (m) { return "Unload failed: " + trPart(m[1]); }],
    [/^Unload all ไม่สำเร็จ: (.*)$/, function (m) { return "Unload all failed: " + trPart(m[1]); }],
    [/^Abort ไม่สำเร็จ: (.*)$/, function (m) { return "Abort failed: " + trPart(m[1]); }],
    [/^โหลด presets ไม่ได้: (.*)$/, function (m) { return "Cannot load presets:" + " " + trPart(m[1]); }],
    [/^โหลด preset ไม่สำเร็จ: (.*)$/, function (m) { return "Load preset failed:" + " " + trPart(m[1]); }],
    [/^บันทึก preset ไม่สำเร็จ: (.*)$/, function (m) { return "Save preset failed:" + " " + trPart(m[1]); }],
    [/^ลบ preset ไม่สำเร็จ: (.*)$/, function (m) { return "Delete preset failed:" + " " + trPart(m[1]); }],
    [/^Export presets ไม่สำเร็จ: (.*)$/, function (m) { return "Export presets failed:" + " " + trPart(m[1]); }],
    [/^ไฟล์ preset JSON ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid preset JSON file:" + " " + trPart(m[1]); }],
    [/^Import presets ไม่สำเร็จ: (.*)$/, function (m) { return "Import presets failed:" + " " + trPart(m[1]); }],
    [/^ลบโมเดลไม่สำเร็จ: (.*)$/, function (m) { return "Delete model failed:" + " " + trPart(m[1]); }],
    [/^โหลดค่าตั้งค่าโมเดลไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load model settings:" + " " + trPart(m[1]); }],
    [/^Operation JSON ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid Operation JSON:" + " " + trPart(m[1]); }],
    [/^Prompt template JSON ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid prompt template JSON:" + " " + trPart(m[1]); }],
    [/^บันทึกไม่สำเร็จ: (.*)$/, function (m) { return "Save failed:" + " " + trPart(m[1]); }],
    [/^คืนค่าโหลดไม่สำเร็จ: (.*)$/, function (m) { return "Reset load defaults failed:" + " " + trPart(m[1]); }],
    [/^ล้างไม่สำเร็จ: (.*)$/, function (m) { return "Clear failed:" + " " + trPart(m[1]); }],
    [/^โหลดผล benchmark ไม่ได้: (.*)$/, function (m) { return "Cannot load benchmark results:" + " " + trPart(m[1]); }],
    [/^Benchmark ไม่สำเร็จ: (.*)$/, function (m) { return "Benchmark failed:" + " " + trPart(m[1]); }],
    [/^เปลี่ยนชื่อคีย์ไม่สำเร็จ: (.*)$/, function (m) { return "Rename key failed:" + " " + trPart(m[1]); }],
    [/^หมุนคีย์ไม่สำเร็จ: (.*)$/, function (m) { return "Rotate key failed:" + " " + trPart(m[1]); }],
    [/^คัดลอกคีย์ไม่สำเร็จ: (.*)$/, function (m) { return "Copy key failed:" + " " + trPart(m[1]); }],
    [/^Export API keys แล้ว — (.*)$/, function (m) { return "API keys exported — " + trPart(m[1]); }],
    [/^Import API keys สำเร็จ: เพิ่ม (\d+) คีย์ · คัดลอกได้ (\d+) · ข้าม (\d+)$/,
      function (m) { return "API keys imported: added " + m[1] + " keys · copyable " + m[2] + " · skipped " + m[3]; }],
    [/^Import API keys สำเร็จ: เพิ่ม (\d+) คีย์ · ข้าม (\d+)$/,
      function (m) { return "API keys imported: added " + m[1] + " keys · skipped " + m[2]; }],
    [/^ชื่อคีย์: (.+)$/, function (m) { return "Key name: " + trPart(m[1]); }],
    [/^คีย์ “(.+?)” ไม่มี token ในไฟล์ \(คีย์เก่า\/Backup \.json\) — นำเข้าแล้วแต่ต้องกด “หมุนคีย์” ก่อนจึงจะคัดลอกได้$/,
      function (m) { return "Key “" + m[1] + "” is missing a token in the file (legacy key / Backup .json) — imported, but press “Rotate key” before copying"; }],
    [/^บันทึกค่าค่าไฟฟ้าไม่สำเร็จ: (.*)$/, function (m) { return "Failed to save power settings: " + trPart(m[1]); }],
    [/^ไฟล์สำรอง API keys ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid API keys backup file: " + trPart(m[1]); }],
    [/^เพิ่ม (\d+) คีย์ · ข้าม (\d+)$/, function (m) { return "Added " + m[1] + " keys · skipped " + m[2]; }],
    [/^โหลดข้อมูลความปลอดภัยไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load security info:" + " " + trPart(m[1]); }],
    [/^ค้นหาไม่สำเร็จ: (.*)$/, function (m) { return "Search failed:" + " " + trPart(m[1]); }],
    [/^ดาวน์โหลดไม่สำเร็จ: (.*)$/, function (m) { return "Download failed:" + " " + trPart(m[1]); }],
    [/^ทำต่อไม่สำเร็จ: (.*)$/, function (m) { return "Resume failed:" + " " + trPart(m[1]); }],
    [/^หยุดไม่สำเร็จ: (.*)$/, function (m) { return "Stop failed:" + " " + trPart(m[1]); }],
    [/^ลบโมเดลภาพไม่สำเร็จ: (.*)$/, function (m) { return "Delete image model failed:" + " " + trPart(m[1]); }],
    [/^ลบไฟล์ไม่สำเร็จ: (.*)$/, function (m) { return "Delete file failed:" + " " + trPart(m[1]); }],
    [/^อัปโหลดไม่สำเร็จ: (.*)$/, function (m) { return "Upload failed:" + " " + trPart(m[1]); }],
    [/^แนบรูปไม่สำเร็จ: (.*)$/, function (m) { return "Attach image failed:" + " " + trPart(m[1]); }],
    [/^สร้างรูปไม่สำเร็จ: (.*)$/, function (m) { return "Image generation failed:" + " " + trPart(m[1]); }],
    [/^โหลดรูปไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load images:" + " " + trPart(m[1]); }],
    [/^คืน VRAM ไม่สำเร็จ: (.*)$/, function (m) { return "Free VRAM failed:" + " " + trPart(m[1]); }],
    [/^ซิงก์ไม่สำเร็จ: (.*)$/, function (m) { return "Sync failed:" + " " + trPart(m[1]); }],
    [/^Export ไม่สำเร็จ: (.*)$/, function (m) { return "Export failed:" + " " + trPart(m[1]); }],
    [/^ไฟล์ JSON ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid JSON file:" + " " + trPart(m[1]); }],
    [/^Import ไม่สำเร็จ: (.*)$/, function (m) { return "Import failed:" + " " + trPart(m[1]); }],
    [/^Backup config ไม่สำเร็จ: (.*)$/, function (m) { return "Config backup failed:" + " " + trPart(m[1]); }],
    [/^Restore config ไม่สำเร็จ: (.*)$/, function (m) { return "Config restore failed:" + " " + trPart(m[1]); }],
    [/^เปิด Terminal ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot open Terminal:" + " " + trPart(m[1]); }],
    [/^โหลดสถานะ Health ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load Health status:" + " " + trPart(m[1]); }],
    [/^ตรวจสถานะ repo ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot check repo status:" + " " + trPart(m[1]); }],
    [/^Reset AI ไม่สำเร็จ: (.*)$/, function (m) { return "Reset AI failed:" + " " + trPart(m[1]); }],
    [/^รีบูตไม่สำเร็จ: (.*)$/, function (m) { return "Reboot failed:" + " " + trPart(m[1]); }],
    [/^ปิดเครื่องไม่สำเร็จ: (.*)$/, function (m) { return "Power off failed:" + " " + trPart(m[1]); }],
    [/^เคลียร์แคชไม่สำเร็จ: (.*)$/, function (m) { return "Clear cache failed:" + " " + trPart(m[1]); }],
    [/^โหลดไม่ได้: (.*)$/, function (m) { return "Cannot load:" + " " + trPart(m[1]); }],
    [/^ตรวจ RGB ไม่สำเร็จ: (.*)$/, function (m) { return "RGB check failed:" + " " + trPart(m[1]); }],
    [/^สั่งไฟ RGB ไม่สำเร็จ: (.*)$/, function (m) { return "RGB command failed:" + " " + trPart(m[1]); }],
    [/^โหลดสถิติคลังรูปไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load library stats:" + " " + trPart(m[1]); }],
    [/^โหลดคลังรูปไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load image library:" + " " + trPart(m[1]); }],
    [/^โหลดคลังรูปเพิ่มไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load more images:" + " " + trPart(m[1]); }],
    [/^ลบรูปไม่สำเร็จ: (.*)$/, function (m) { return "Delete image failed:" + " " + trPart(m[1]); }],
    [/^RAM\/VRAM ไม่พอ: (.*)$/, function (m) { return "Not enough RAM/VRAM:" + " " + trPart(m[1]); }],
    [/^ไม่สำเร็จ: (.*)$/, function (m) { return "Failed:" + " " + trPart(m[1]); }],
    [/^โหลดข้อมูล log ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load log metadata:" + " " + trPart(m[1]); }],
    [/^Prune log ไม่สำเร็จ: (.*)$/, function (m) { return "Prune log failed:" + " " + trPart(m[1]); }],
    [/^โหลดข้อมูลการใช้ไฟไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load power usage:" + " " + trPart(m[1]); }],
    [/^เริ่มติดตั้งไม่สำเร็จ: (.*)$/, function (m) { return "Cannot start install:" + " " + trPart(m[1]); }],
    [/^เช็คอัปเดตไม่สำเร็จ: (.*)$/, function (m) { return "Update check failed:" + " " + trPart(m[1]); }],
    [/^เริ่มอัปเดตไม่สำเร็จ: (.*)$/, function (m) { return "Cannot start update:" + " " + trPart(m[1]); }],
    [/^Restart ไม่สำเร็จ: (.*)$/, function (m) { return "Restart failed:" + " " + trPart(m[1]); }],
    [/^Restart llama-swap ไม่สำเร็จ: (.*)$/, function (m) { return "llama-swap restart failed:" + " " + trPart(m[1]); }],
    [/^บันทึกการตั้งค่าไม่สำเร็จ: (.*)$/, function (m) { return "Cannot save settings:" + " " + trPart(m[1]); }],
    [/^git fetch ไม่สำเร็จ: (.*)$/, function (m) { return "git fetch failed:" + " " + trPart(m[1]); }],
    [/^อัปเดตไม่สำเร็จ: (.*)$/, function (m) { return "Update failed:" + " " + trPart(m[1]); }],
    [/^Rollback ไม่สำเร็จ: (.*)$/, function (m) { return "Rollback failed:" + " " + trPart(m[1]); }],
    [/^เตรียม Reset ไม่สำเร็จ: (.*)$/, function (m) { return "Prepare reset failed:" + " " + trPart(m[1]); }],
    [/^Reset ไม่สำเร็จ: (.*)$/, function (m) { return "Reset failed:" + " " + trPart(m[1]); }],
    [/^โหลดแผนลบ AI ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot load Delete AI plan:" + " " + trPart(m[1]); }],
    [/^ลบ AI ไม่สำเร็จ: (.*)$/, function (m) { return "Delete AI failed:" + " " + trPart(m[1]); }],
    [/^ข้อผิดพลาดล่าสุด: (.*)$/, function (m) { return "Last error:" + " " + trPart(m[1]); }],
    [/^ตรวจสถานะไม่สำเร็จ: (.*)$/, function (m) { return "Health check failed:" + " " + trPart(m[1]); }],
    [/^อ่านไฟล์ \.zip ไม่ได้: (.*)$/, function (m) { return "Cannot read .zip file:" + " " + trPart(m[1]); }],
    [/^ไฟล์ใน zip ใหญ่เกินกำหนด: (.*)$/, function (m) { return "A file inside the zip is too large:" + " " + trPart(m[1]); }],
    [/^อ่านไฟล์ใน zip ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot read a file in the zip:" + " " + trPart(m[1]); }],
    [/^model-config ไม่ถูกต้อง: (.*)$/, function (m) { return "Invalid model-config:" + " " + trPart(m[1]); }],
    [/^model-config ต้องเป็น object: (.*)$/, function (m) { return "model-config must be an object:" + " " + trPart(m[1]); }],
    [/^ไม่รองรับค่าตั้งค่า load: (.*)$/, function (m) { return "Unsupported load setting:" + " " + trPart(m[1]); }],
    [/^ไม่พบสคริปต์ติดตั้ง: (.*)$/, function (m) { return "Install script not found:" + " " + trPart(m[1]); }],
    [/^ไม่รู้จักตัวเลือก: (.*)$/, function (m) { return "Unknown option:" + " " + trPart(m[1]); }],
    [/^ลบโมเดล “(.+?)” ออกจากดิสก์ถาวร\?(.*)$/, function (m) {
      var tail = (m[2] || "").trim();
      var parts = [];
      if (tail) {
        var marker = "ไม่สามารถกู้คืนได้";
        if (tail.slice(-marker.length) === marker) {
          var rest = tail.slice(0, -marker.length).trim();
          if (rest) parts.push(trPart(rest));
          parts.push("This cannot be undone");
        } else {
          parts.push(trPart(tail));
        }
      }
      return "Permanently delete model “" + m[1] + "” from disk?" + (parts.length ? "\n\n" + parts.join("\n\n") : "");
    }],
    [/^พิมพ์ (.+?) \(ตัวพิมพ์ใหญ่ทั้งหมด\) เพื่อยืนยัน$/, function (m) { return "Type " + m[1] + " (all caps) to confirm"; }],
    [/^ComfyUI (.+?) สำเร็จ(.*)$/, function (m) { return "ComfyUI " + m[1] + " succeeded" + trPart(m[2]); }],
    [/^ComfyUI (.+?) ไม่สำเร็จ: (.*)$/, function (m) { return "ComfyUI " + m[1] + " failed: " + trPart(m[2]); }],
    [/^ComfyUI (.+?) ไม่สำเร็จ$/, function (m) { return "ComfyUI " + m[1] + " failed"; }],
    [/^พร้อมใช้งาน • llama-swap (.*?) • โหลดอยู่ (\d+) โมเดล( \(รวม Strata\))? • มี ([\d,]+) โมเดลใน registry$/,
      function (m) { return "Ready • llama-swap " + m[1] + " • " + m[2] + " loaded" + (m[3] ? " (including Strata)" : "") + " • " + m[4] + " models in the registry"; }],
    [/^Loaded (.+?)( in [\d.]+ s)? · บันทึกค่าโหลดใหม่แล้ว$/,
      function (m) { return "Loaded " + m[1] + (m[2] || "") + " · new load settings saved"; }],
    [/^โหลด (.+?) แล้ว(.*)$/, function (m) { return "Loaded " + m[1] + m[2]; }],
    [/^Export (.+?) presets แล้ว$/, function (m) { return "Exported " + m[1] + " presets"; }],
    [/^Import (\d+) presets\? ระบบจะเพิ่มเป็นรายการใหม่ ไม่ทับ preset เดิม$/,
      function (m) { return "Import " + m[1] + " presets?\n\nThey are added as new entries and existing presets are not overwritten"; }],
    [/^Import (\d+) presets แล้ว(.*)$/, function (m) { return "Imported " + m[1] + " presets" + trPart(m[2]); }],
    [/^· ข้าม (.+)$/, function (m) { return "· skipped " + m[1]; }],
    [/^· ช่วง (.+?) นาที$/, function (m) { return "· window " + m[1] + " min"; }],
    [/^· มีไฟล์แก้ค้าง (.+?) ไฟล์$/, function (m) { return "· dirty files: " + m[1]; }],
    [/^· restart llama-swap แล้ว$/, function () { return "· llama-swap restarted"; }],
    [/^(.+?) แต่ resync llama-swap ไม่สำเร็จ: (.*)$/,
      function (m) { return trPart(m[1]) + " but the llama-swap resync failed: " + trPart(m[2]); }],
    [/^(.+?) — resync config llama-swap แล้ว · ใช้ค่าใหม่เมื่อโหลดครั้งถัดไป \(ถ้าโหลดอยู่ให้ Unload แล้ว Load ใหม่\)$/,
      function (m) { return trPart(m[1]) + " — llama-swap config resynced · new values apply on the next load (if loaded, Unload then Load again)"; }],
    [/^(.+?) — กลับเป็นค่าเริ่มต้นและ resync config llama-swap แล้ว$/,
      function (m) { return trPart(m[1]) + " — restored to defaults and the llama-swap config was resynced"; }],
    [/^Strata · แยกพอร์ต (.+?) · (.+)$/,
      function (m) {
        var rest = m[2].split(" · ").map(function (x) { return trPart(x); }).join(" · ");
        return "Strata · separate port " + m[1] + " · " + rest;
      }],
    [/^(\d+) ข้อความ(.*)$/, function (m) { return m[1] + " messages" + trPart(m[2]); }],
    [/^\[ไฟล์แนบ: (.+?)\] ``` (.*?) ```$/,
      function (m) { return "[Attachment: " + m[1] + "]\n```\n" + m[2] + "\n```"; }],
    [/^MoE CPU offload(?: \((.+?)\)|([^:\s].*?))?: ~(.+?)% routed experts อยู่บน RAM$/,
      function (m) {
        var why = m[1] || m[2];
        return "MoE CPU offload" + (why ? " (" + trPart(why) + ")" : "") + ": ~" + m[3] + "% routed experts in system RAM";
      }],
    [/^เริ่ม benchmark (.+?) — อาจใช้เวลาหลายนาที$/, function (m) { return "Starting benchmark " + m[1] + " — this may take several minutes"; }],
    [/^สร้างคีย์ “(.+?)” แล้ว$/, function (m) { return "Key “" + m[1] + "” created"; }],
    [/^ชื่อใหม่สำหรับคีย์ “(.+?)”$/, function (m) { return "New name for key “" + m[1] + "”"; }],
    [/^เปลี่ยนชื่อคีย์เป็น “(.+?)” แล้ว$/, function (m) { return "Key renamed to “" + m[1] + "”"; }],
    [/^ลบคีย์ “(.+?)” \?$/, function (m) { return "Delete key “" + m[1] + "”?"; }],
    [/^ลบคีย์ “(.+?)” แล้ว$/, function (m) { return "Key “" + m[1] + "” deleted"; }],
    [/^หมุนคีย์ “(.+?)” \? คีย์เดิมจะใช้ไม่ได้ทันที และระบบจะแสดงคีย์ใหม่ให้คัดลอก$/,
      function (m) { return "Rotate key “" + m[1] + "”?\n\nThe old key stops working immediately and a new key will be shown to copy"; }],
    [/^หมุนคีย์ “(.+?)” แล้ว — คัดลอกคีย์ใหม่ก่อนปิด$/,
      function (m) { return "Key “" + m[1] + "” rotated — copy the new key before closing"; }],
    [/^ข้ามคีย์ “(.+?)” \(id ซ้ำ\)$/,
      function (m) { return "Skipped key “" + m[1] + "” (duplicate id)"; }],
    [/^ข้ามคีย์ “(.+?)” \(คีย์ซ้ำ\)$/,
      function (m) { return "Skipped key “" + m[1] + "” (duplicate key)"; }],
    [/^ข้ามคีย์ “(.+?)” \(prefix ซ้ำ\)$/,
      function (m) { return "Skipped key “" + m[1] + "” (duplicate prefix)"; }],
    [/^ข้ามคีย์ “(.+?)” \(ชื่อซ้ำ\)$/,
      function (m) { return "Skipped key “" + m[1] + "” (duplicate name)"; }],
    [/^remember\s*:\s*(.+?) วัน$/, function (m) { return "remember    : " + m[1] + " days"; }],
    [/^fallback\s*:\s*(.+?) ชั่วโมง \(ไม่เลือกจำ\)$/, function (m) { return "fallback    : " + m[1] + " hours (remember unchecked)"; }],
    [/^กำลังแสดงเฉพาะ “(.+?)” — ตาราง By API \/ key ยังแสดงทุกคีย์เพื่อเปรียบเทียบ$/,
      function (m) { return "Showing only “" + m[1] + "” — the By API / key table still lists every key for comparison"; }],
    [/^เฉพาะ (.+)$/, function (m) { return m[1] === "key ที่เลือก" ? "selected key" : "only " + m[1]; }],
    [/^กรองเฉพาะ (.+?) แล้ว$/, function (m) { return "Filtered to " + m[1]; }],
    [/^กำลังค้นหา “(.+?)” บน Hugging Face…$/, function (m) { return "Searching “" + m[1] + "” on Hugging Face…"; }],
    [/^(.+?) ไฟล์ \.safetensors \(ใช้ได้กับ ComfyUI\) · เทียบ VRAM (.+?) GB$/,
      function (m) { return m[1] + " .safetensors files (works with ComfyUI) · VRAM reference " + m[2] + " GB"; }],
    [/^(.+?) ไฟล์ \.gguf · เทียบ VRAM (.+?) GB$/,
      function (m) { return m[1] + " .gguf files · VRAM reference " + m[2] + " GB"; }],
    [/^เริ่มดาวน์โหลด (.+?) → (.+)$/, function (m) { return "Starting download " + m[1] + " → " + m[2]; }],
    [/^โหมด (.+?) ต้องการไฟล์ (.+?) — สลับโหมดหรือแก้ URL$/,
      function (m) { return "Mode " + trPart(m[1]) + " requires " + m[2] + " files — switch mode or fix the URL"; }],
    [/^(.+?) · พร้อมใช้กับ CheckpointLoaderSimple$/,
      function (m) { return m[1] + " · ready for CheckpointLoaderSimple"; }],
    [/^ลบโมเดลภาพ “(.+?)” ออกจากดิสก์ถาวร\? ไม่สามารถกู้คืนได้$/,
      function (m) { return "Permanently delete image model “" + m[1] + "” from disk?\n\nThis cannot be undone"; }],
    [/^ลบไฟล์ (.+?) “(.+?)” ออกจากดิสก์ถาวร\? ไม่สามารถกู้คืนได้$/,
      function (m) { return "Permanently delete " + trPart(m[1]) + " file “" + m[2] + "” from disk?\n\nThis cannot be undone"; }],
    [/^กำลังอัปโหลด (.+?) \((.+?)\)…$/, function (m) { return "Uploading " + m[1] + " (" + m[2] + ")…"; }],
    [/^กำลังอัปโหลด (.+?)…$/, function (m) { return "Uploading " + m[1] + "…"; }],
    [/^เสร็จ: (.+?) พร้อมใช้ทันที$/, function (m) { return "Done: " + m[1] + " ready to use immediately"; }],
    [/^อัปโหลด (.+?) แล้ว — พร้อมใช้เลย ไม่ต้องรีสตาร์ท$/,
      function (m) { return m[1] + " uploaded — ready to use, no restart needed"; }],
    [/^อัปโหลดไม่สำเร็จ \(HTTP (.+?)\)$/, function (m) { return "Upload failed (HTTP " + m[1] + ")"; }],
    [/^แนบรูปแล้ว: (.+?) — ใส่ prompt แล้วกดสร้างรูปได้เลย$/,
      function (m) { return "Image attached: " + m[1] + " — enter a prompt and generate"; }],
    [/^สร้างรูปเสร็จ (.+?) รูป$/, function (m) { return "Generated " + m[1] + " image(s)"; }],
    [/^คืน VRAM แล้ว · ใช้ (.+?) MiB$/, function (m) { return "VRAM freed · using " + m[1] + " MiB"; }],
    [/^ซิงก์ Open WebUI แล้ว · (.+?) โมเดล$/, function (m) { return "Synced Open WebUI · " + m[1] + " model(s)"; }],
    [/^(\S+) บรรทัด · หมวด (.*)$/, function (m) {
      var cat = m[2], level = "", q = "", hide = false;
      var hm = cat.match(/ · ซ่อน polling GET$/);
      if (hm) { hide = true; cat = cat.slice(0, hm.index); }
      var qm = cat.match(/ · ค้นหา “(.*)”$/);
      if (qm) { q = qm[1]; cat = cat.slice(0, qm.index); }
      var lm = cat.match(/ · ระดับ (.*)$/);
      if (lm) { level = lm[1]; cat = cat.slice(0, lm.index); }
      var catOut = cat === "ทั้งหมด" ? "all" : trPart(cat);
      return m[1] + " lines · category " + catOut +
        (level ? " · level " + trPart(level) : "") +
        (q ? " · search “" + q + "”" : "") +
        (hide ? " · hiding polling GET" : "");
    }],
    [/^(.+?) · อัปเดต (.+?) · ตัวอย่างทุก (.+?) วิ · เก็บย้อนหลัง (.+?) วัน(.*)$/, function (m) {
      var tail = m[5] || "";
      var extra = "";
      var wm = tail.match(/^ · ช่วง (.+?) นาที(.*)$/);
      if (wm) { extra += " · window " + wm[1] + " min"; tail = wm[2]; }
      var rm = tail.match(/^ · ([^ ]+)\/kWh · PSU (.+?)%$/);
      if (rm) { extra += " · " + rm[1] + "/kWh · PSU " + rm[2] + "%"; tail = ""; }
      return trPart(m[1]) + " · updated " + m[2] + " · samples every " + m[3] + "s · retention " + m[4] + " days" + extra + (tail ? trPart(tail) : "");
    }],
    [/^Resync สำเร็จ \((.+?)\)$/, function (m) { return "Resync succeeded (" + m[1] + ")"; }],
    [/^Resync ไม่สำเร็จ: (.*)$/, function (m) { return "Resync failed: " + trPart(m[1]); }],
    [/^เปิด · (.+?) นาที$/, function (m) { return "On · " + m[1] + " minutes"; }],
    [/^เปิด auto-unload หลัง idle (.+?) นาที$/, function (m) { return "Auto-unload enabled after " + m[1] + " idle minutes"; }],
    [/^Import สำเร็จ · presets (.+?) · keys (.+?) · model configs (.+)$/,
      function (m) { return "Import succeeded · presets " + m[1] + " · keys " + m[2] + " · model configs " + m[3]; }],
    [/^Restore config สำเร็จ · presets (.+?) · keys (.+?) · model configs (.+)$/,
      function (m) { return "Config restore succeeded · presets " + m[1] + " · keys " + m[2] + " · model configs " + m[3]; }],
    [/^(\S+) (.+?) เสร็จ(.*)$/, function (m) { return trPart(m[1]) + " " + m[2] + " completed" + m[3]; }],
    [/^llama-swap(?: (.+?))? · (.+?) โมเดล$/,
      function (m) { return "llama-swap" + (m[1] ? " " + m[1] : "") + " · " + m[2] + " models"; }],
    [/^(.+) · เชื่อมต่ออยู่$/, function (m) { return m[1] + " · connected"; }],
    [/^(.+) · ไม่ได้เชื่อมต่อ$/, function (m) { return m[1] + " · disconnected"; }],
    [/^([\d.,]+ (?:B|KB|MB|GB|TB)) · ([\d,]+) ไฟล์$/, function (m) { return m[1] + " · " + m[2] + " files"; }],
    [/^แคช __pycache__ (.+?) โฟลเดอร์ · stale \.part (.+?) ไฟล์ · state \.tmp (.+?) ไฟล์ · เกณฑ์ \.part ค้าง (.+?) นาที · กำลังดาวน์โหลด (.+)$/,
      function (m) { return "Cache __pycache__ " + m[1] + " folders · stale .part " + m[2] + " files · state .tmp " + m[3] + " files · stale .part threshold " + m[4] + " min · downloading " + m[5]; }],
    [/^เคลียร์แคช\/ไฟล์ชั่วคราว\? จะลบ (.+?) ไฟล์ \(~(.+?)\) — เฉพาะ __pycache__, \.part ที่ค้าง และ \.tmp เก่า \(ไม่แตะโมเดล\/รูปภาพ\/state\)$/,
      function (m) { return "Clear cache/temp files?\n\nWill delete " + m[1] + " files (~" + m[2] + ") — only __pycache__, stale .part and old .tmp (models/images/state are untouched)"; }],
    [/^เคลียร์แคชแล้ว · ลบ (.+?) ไฟล์ · คืน (.+)$/,
      function (m) { return "Cache cleared · removed " + m[1] + " files · freed " + m[2]; }],
    [/^Restart llama-swap แล้ว(.*)$/, function (m) { return "llama-swap restarted" + m[1]; }],
    [/^กำลัง (\S+) Open WebUI…$/, function (m) {
      var v = m[1].toLowerCase();
      return (v === "start" ? "Starting" : v === "restart" ? "Restarting" : trPart(m[1])) + " Open WebUI…";
    }],
    [/^(.+) Open WebUI แล้ว$/, function (m) {
      var v = m[1];
      return (v === "Start" ? "Started" : v === "Restart" ? "Restarted" : trPart(v)) + " Open WebUI";
    }],
    [/^(.+) Open WebUI ไม่สำเร็จ: (.*)$/, function (m) {
      var v = m[1];
      var en = /^(start|stop|restart)$/i.test(v) ? v.toLowerCase() : trPart(v).toLowerCase();
      return "Open WebUI " + en + " failed: " + trPart(m[2]);
    }],
    [/^(.+) Open WebUI ไม่สำเร็จ$/, function (m) {
      var v = m[1];
      var en = /^(start|stop|restart)$/i.test(v) ? v.toLowerCase() : trPart(v).toLowerCase();
      return "Open WebUI " + en + " failed";
    }],
    [/^กำลัง restart (.+?)…$/, function (m) { return "Restarting " + m[1] + "…"; }],
    [/^Restart (.+?) แล้ว$/, function (m) { return m[1] + " restarted"; }],
    [/^Restart (.+?) ไม่สำเร็จ: (.*)$/, function (m) { return "Restart " + m[1] + " failed: " + trPart(m[2]); }],
    [/^Restart (.+?) ไม่สำเร็จ$/, function (m) { return "Restart " + m[1] + " failed"; }],
    [/^(\S+) (.+?) ไม่สำเร็จ$/, function (m) { return trPart(m[1]) + " " + m[2] + " failed"; }],
    [/^อุปกรณ์ RGB #(.+)$/, function (m) { return "RGB device #" + m[1]; }],
    [/^ตรวจแล้ว: ผิดปกติ(.*)$/, function (m) {
      var s = m[1] || "";
      if (!s) return "Checked: unhealthy";
      if (s.indexOf(" — ") === 0) return "Checked: unhealthy — " + trPart(s.slice(3));
      return "Checked: unhealthy " + trPart(s);
    }],
    [/^มี commit ใหม่ที่ upstream (\S+) รายการ(.*)$/,
      function (m) { return "New commits at upstream: " + m[1] + trPart(m[2]); }],
    [/^นำหน้า upstream (\S+) รายการ(.*)$/,
      function (m) { return "Ahead of upstream by " + m[1] + " commit(s)" + trPart(m[2]); }],
    [/^ต้องมี repo สะอาดและ upstream เป็น fast-forward หลังอัปเดต: (.+)$/,
      function (m) { return "The repo must be clean and upstream fast-forwardable\nAfter update: " + trPart(m[1]); }],
    [/^อัปเดตแล้ว (\S+) → (\S+)(.*)$/,
      function (m) { return "Updated " + m[1] + " → " + m[2] + trPart(m[3]); }],
    [/^จะ git reset --hard ไปยัง (.+?) — ระบบจะสร้าง safety backup tag ก่อนย้อนกลับ$/,
      function (m) { return "Will git reset --hard to " + trPart(m[1]) + " — a safety backup tag will be created first"; }],
    [/^เป้าหมาย: (.+?) คืน state snapshot: (.+?) หลัง rollback: (.+)$/,
      function (m) { return "Target: " + trPart(m[1]) + "\nRestore state snapshot: " + trPart(m[2]) + "\nAfter rollback: " + trPart(m[3]); }],
    [/^Rollback แล้ว (\S+) → (\S+) \(([^)]+)\)(.*)$/,
      function (m) { return "Rolled back " + m[1] + " → " + m[2] + " (" + m[3] + ")" + trPart(m[4]); }],
    [/^จะล้าง: (.+?) สำรองก่อนล้าง: (.+)$/,
      function (m) { return "Will reset:\n" + m[1] + "\n\nBackup before reset: " + trPart(m[2]); }],
    [/^ตัวเลือก: (.+?) จะลบ: (.+?) เก็บไว้: (.+)$/,
      function (m) { return "Options: " + trPart(m[1]) + "\nWill remove: " + m[2] + "\nKept: " + m[3]; }],
    [/^ลบ AI ถูกบล็อก: (.+?) — ใช้คำสั่งรันด้วยมือด้านบน$/,
      function (m) { return "Delete AI blocked: " + trPart(m[1]) + " — use the manual command above"; }],
    [/^ส่งคำสั่งลบ AI แล้ว · เริ่มใน (.+?) วิ · (.*)$/,
      function (m) { return "Delete AI command sent · starts in " + m[1] + "s · " + trPart(m[2]); }],
    [/^Cannot load logs: (.*)$/, function (m) { return "Cannot load logs: " + trPart(m[1]); }],
    [/^อ่านไฟล์ (.+?) ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot read file " + m[1] + ": " + trPart(m[2]); }],
    [/^อ่านรูป (.+?) ไม่สำเร็จ: (.*)$/, function (m) { return "Cannot read image " + m[1] + ": " + trPart(m[2]); }],

    /* --- server.py dynamic messages --- */
    [/^ตัวช่วยระบบ llama-swap-sync\/scan ยังเป็นเวอร์ชันเก่าที่ยังไม่รองรับ per-model load overrides — กรุณารัน: sudo bash (.+)$/,
      function (m) { return "The system llama-swap-sync/scan helper is too old to support per-model load overrides — please run: sudo bash " + m[1]; }],
    [/^import ได้ไม่เกิน (.+?) presets ต่อครั้ง$/, function (m) { return "You can import at most " + m[1] + " presets at a time"; }],
    [/^มี presets เกินกำหนด \((.+?)\)$/, function (m) { return "Too many presets (limit " + m[1] + ")"; }],
    [/^MoE CPU offload: ย้าย routed experts ~(.+?)% ไป System RAM · เหลือ attention\/shared\/embeddings \+ KV cache บน VRAM$/,
      function (m) { return "MoE CPU offload: moves ~" + m[1] + "% of routed experts to System RAM · attention/shared/embeddings + KV cache stay on VRAM"; }],
    [/^GPU layers (.+?)\/(.+?) — ส่วนที่เหลือคำนวณไว้ใน System RAM$/,
      function (m) { return "GPU layers " + m[1] + "/" + m[2] + " — the rest is calculated in System RAM"; }],
    [/^Strata ไม่รองรับสถาปัตยกรรมของโมเดลนี้ \((.*?)\) — รองรับเฉพาะ (.*)$/,
      function (m) { return "Strata does not support this model architecture (" + m[1] + ") — supported: " + m[2]; }],
    [/^Strata backend ไม่ได้ทำงานที่ (.+?) — เริ่มแยกพอร์ตด้วย: (.+)$/,
      function (m) { return "Strata backend is not running at " + m[1] + " — start it on a separate port with: " + m[2]; }],
    [/^strata_port (.+?) ต้องแยกจากพอร์ต llama-swap\/dashboard — เลือกพอร์ตอื่น \(เช่น (.+?)\)$/,
      function (m) { return "strata_port " + m[1] + " must be separate from the llama-swap/dashboard ports — choose another port (e.g. " + m[2] + ")"; }],
    [/^พอดี VRAM \(ว่าง (.+?) GB\)$/, function (m) { return "fits in VRAM (free " + m[1] + " GB)"; }],
    [/^ใช้ RAM ช่วย \(VRAM ว่าง (.+?)\/(.+?) GB\)$/, function (m) { return "uses RAM offload (VRAM free " + m[1] + "/" + m[2] + " GB)"; }],
    [/^ใหญ่เกิน (.+?) GB$/, function (m) { return "larger than " + m[1] + " GB"; }],
    [/^ไฟล์ต้องลงท้ายด้วย (.+?) สำหรับชนิด (.+)$/, function (m) { return "File must end with " + m[1] + " for type " + m[2]; }],
    [/^ไฟล์ต้องลงท้ายด้วย (.+)$/, function (m) { return "File must end with " + m[1]; }],
    [/^(.+?) ต้องเป็น true\/false$/, function (m) { return m[1] + " must be true/false"; }],
    [/^(.+?) กำลัง(.+?)อยู่$/, function (m) {
      var v = m[2];
      return trPart(m[1]) + " is " + (v === "อัปเดต" ? "updating" : v === "ติดตั้ง" ? "installing" : "processing");
    }],
    [/^(?![\d\/]+$)(.+?) ติดตั้งแล้ว$/, function (m) { return trPart(m[1]) + " is already installed"; }],
    [/^(.+?) ยังไม่ได้ติดตั้ง$/, function (m) { return trPart(m[1]) + " is not installed"; }],
    [/^ลองผิดหลายครั้งเกินไป — รออีก (\S+) วินาที$/, function (m) { return "Too many attempts — retry in " + m[1] + "s"; }],
    [/^รหัส 2FA ผิดหลายครั้ง — รออีก (\S+) วินาที$/, function (m) { return "Too many wrong 2FA codes — retry in " + m[1] + "s"; }],
    [/^ไม่พบไฟล์ (\S+): (.*)$/, function (m) { return "File " + m[1] + " not found: " + m[2]; }],
    [/^ยังไม่มีไฟล์ (.+?) — ดาวน์โหลดหรืออัปโหลดไปที่ (.+)$/,
      function (m) { return "No " + m[1] + " files yet — download or upload to " + m[2]; }],
    [/^ยังไม่มีโมเดลภาพ — ดาวน์โหลด checkpoint ไปที่ (.+)$/,
      function (m) { return "No image models yet — download a checkpoint to " + m[1]; }],
    [/^ไม่พบโมเดลภาพ: (.*)$/, function (m) { return "Image model not found: " + m[1]; }],
    [/^ไม่พบ LoRA: (.*)$/, function (m) { return "LoRA not found: " + m[1]; }],
    [/^โมเดลนี้ตั้งค่า backend เป็น Strata — ไม่โหลดผ่าน llama-swap; เริ่ม Strata แยกพอร์ตด้วย: (.+)$/,
      function (m) { return "This model is configured to use the Strata backend — it is not loaded via llama-swap; start Strata on a separate port with: " + m[1]; }],
    [/^ComfyUI (\S+) ไม่สำเร็จหรือยังไม่พร้อม \(ready=(.+?), active=(.+?)\)$/,
      function (m) { return "ComfyUI " + m[1] + " failed or is not ready (ready=" + m[2] + ", active=" + m[3] + ")"; }],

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
    [/^พร้อมใช้งาน • llama-swap v(.+?) • โหลดอยู่ (\d+) โมเดล( \(รวม Strata\))? • มี ([\d,]+) โมเดลใน registry$/,
      function (m) { return "Ready • llama-swap v" + m[1] + " • " + m[2] + " loaded" + (m[3] ? " (including Strata)" : "") + " • " + m[4] + " models in the registry"; }],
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
    [/^คืน VRAM แล้ว · unload (\d+) โมเดล(.*)$/, function (m) {
      var tail = (m[2] || "").replace(/^ · หยุด Strata แล้ว/, " · stopped Strata");
      return "VRAM freed · unloaded " + m[1] + " model(s)" + trPart(tail);
    }],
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
    [/^· ระดับ (.+)$/, function (m) { return "· level " + trPart(m[1]); }],
    [/^· ค้นหา “(.+?)”$/, function (m) { return "· search “" + m[1] + "”"; }],
    [/^([\d,]+) บรรทัด · หมวด (.+?)(?: · ระดับ (.+?))?(?: · ค้นหา “(.+)?”)?(?: · ซ่อน polling GET)?$/,
      function (m) {
        var hide = / · ซ่อน polling GET$/.test(m[0]);
        return m[1] + " lines · category " + m[2] +
          (m[3] ? " · level " + m[3] : "") +
          (m[4] ? " · search “" + m[4] + "”" : "") +
          (hide ? " · hiding polling GET" : "");
      }],
    [/^(\d+) หมวด · (.+) · เก็บย้อนหลัง (.+?) วัน · สูงสุด (.+?) \/ ไฟล์ · (.+?) backups$/,
      function (m) { return m[1] + " categories · " + m[2] + " · retention " + m[3] + " days · max " + m[4] + " / file · " + m[5] + " backups"; }],
    [/^โหลดข้อมูล log ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot load log metadata: " + m[1]; }],
    [/^Cannot load logs: (.+)$/, function (m) { return "Cannot load logs: " + m[1]; }],
    [/^Prune log แล้ว · ลบ ([\d,]+) ไฟล์$/, function (m) { return "Log pruned · removed " + m[1] + " file(s)"; }],
    [/^Prune log ไม่สำเร็จ: (.+)$/, function (m) { return "Prune log failed: " + m[1]; }],
    [/^(Now|Hour|Day|Week|Month|Year) · อัปเดต (.+?) · ตัวอย่างทุก (.+?) วิ · เก็บย้อนหลัง (.+?) วัน(?: · ช่วง (.+?) นาที)?(?: · (.+?)\/kWh · PSU (.+?)%)?$/,
      function (m) {
        return m[1] + " · updated " + m[2] + " · samples every " + m[3] + "s · retention " + m[4] + " days" +
          (m[5] ? " · window " + m[5] + " min" : "") +
          (m[6] ? " · " + m[6] + "/kWh · PSU " + m[7] + "%" : "");
      }],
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
    [/^Strata ทำงานอยู่ที่ (.+?) — แชทของโมเดลนี้จะส่งไป Strata โดยไม่โหลดผ่าน llama-swap(.*)$/,
      function (m) { return "Strata is running at " + m[1] + " — chat for this model goes to Strata without loading via llama-swap" + trPart(m[2]); }],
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
    [/^(.+?) · (.+?) ไฟล์$/, function (m) { return trPart(m[1]) + " · " + trPart(m[2]) + " files"; }],
    [/^โค้ดล่าสุดแล้ว และ repo สะอาด$/, function () { return "Code is up to date and the repo is clean"; }],
    [/^โค้ดล่าสุดแล้ว · มีไฟล์แก้ค้าง ([\d,]+) ไฟล์ — ต้อง commit\/stash ก่อนอัปเดต$/,
      function (m) { return "Code is up to date · " + m[1] + " dirty file(s) — commit/stash before updating"; }],
    [/^มีไฟล์แก้ค้าง ([\d,]+) ไฟล์ — ต้อง commit\/stash ก่อนอัปเดต$/,
      function (m) { return m[1] + " dirty file(s) — commit/stash before updating"; }],
    [/^มี commit ใหม่ที่ upstream ([\d,]+) รายการ · มีไฟล์แก้ค้าง ([\d,]+) ไฟล์$/,
      function (m) { return "New commits at upstream: " + m[1] + " · dirty files: " + m[2]; }],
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
    [/^ลบ AI ถูกบล็อก: (.+?) — ใช้คำสั่งรันด้วยมือด้านบน$/, function (m) { return "Delete AI blocked: " + m[1] + " — use the manual command above"; }],

    /* --- Tailscale tab --- */
    [/^(\d+)\/(\d+) ออนไลน์$/, function (m) { return m[1] + "/" + m[2] + " online"; }],
    [/^(.+?) · ต้องล็อกอิน$/, function (m) { return trPart(m[1]) + " · login required"; }],
    [/^(.+?) · service หยุดอยู่$/, function (m) { return trPart(m[1]) + " · service stopped"; }],
    [/^(.+?) · เชื่อมต่อแล้ว$/, function (m) { return trPart(m[1]) + " · connected"; }],
    [/^(.+?) · ยังไม่เชื่อมต่อ$/, function (m) { return trPart(m[1]) + " · not connected"; }],
    [/^เริ่มล็อกอิน Tailscale ไม่สำเร็จ: (.*)$/,
      function (m) { return "Failed to start Tailscale login: " + trPart(m[1]); }],
    [/^ยกเลิกการล็อกอินไม่สำเร็จ: (.*)$/,
      function (m) { return "Failed to cancel login: " + trPart(m[1]); }],
    [/^ออกจาก Tailscale ไม่สำเร็จ: (.*)$/,
      function (m) { return "Failed to sign out of Tailscale: " + trPart(m[1]); }],
    [/^ตัดการเชื่อมต่อ ?ไม่สำเร็จ: (.*)$/,
      function (m) { return "Failed to disconnect: " + trPart(m[1]); }],
    [/^Tailscale login เกินเวลา (\d+) วินาที$/,
      function (m) { return "Tailscale login timed out after " + m[1] + "s"; }],
    [/^tailscale up ออกด้วยรหัส (-?\d+)$/,
      function (m) { return "tailscale up exited with code " + m[1]; }],
    [/^tailscale (\S+) ออกด้วยรหัส (-?\d+)$/,
      function (m) { return "tailscale " + m[1] + " exited with code " + m[2]; }],
    [/^tailscale (\S+) ใช้เวลาเกิน (\d+) วินาที$/,
      function (m) { return "tailscale " + m[1] + " timed out after " + m[2] + "s"; }],
    [/^ต้องยืนยันก่อนดำเนินการ Tailscale \((.+)\) \(confirm: true\)$/,
      function (m) { return "Confirmation required before running Tailscale (" + m[1] + ") (confirm: true)"; }]
  ];

  /* ------------------------------------------------------------------------
     Additional phrases (files panel, system update, dashboard restart, …).
     EXTRA_RULES_FIRST run before the main rules, EXTRA_RULES_LAST after them
     (generic catch-alls that must not shadow a more specific rule).
     ---------------------------------------------------------------------- */
  var EXTRA_EXACT = {
    "ยังไม่พบไฟล์ PLE/MTP": "No PLE/MTP files found",
    "ไฟล์ .strata": ".strata files",
    "ยังไม่มีไฟล์ .strata": "No .strata files yet",
    "อัปเดตนี้มีการเปลี่ยนแปลงระดับระบบ แนะนำให้รัน ./install.sh": "This update changes system files — run ./install.sh",
    "คัดลอกคำสั่ง": "Copy command",
    "ทำเครื่องหมายว่าติดตั้งแล้ว": "Mark as installed",
    "ทำเครื่องหมายว่าติดตั้งแล้ว?": "Mark as installed?",
    "เป้าหมาย Rollback (tag / commit)": "Rollback target (tag / commit)",
    "Restart Dashboard หลังอัปเดต / rollback": "Restart Dashboard after update / rollback",
    "รีสตาร์ตแดชบอร์ด": "Restart dashboard",
    "รีสตาร์ตแดชบอร์ด?": "Restart dashboard?",
    "กำลังรีสตาร์ตแดชบอร์ด...": "Restarting dashboard...",
    "แดชบอร์ดกลับมาแล้ว — กำลังโหลดหน้าใหม่...": "Dashboard is back — reloading...",
    "รีสตาร์ตแดชบอร์ดใช้เวลานานกว่าปกติ — กดโหลดหน้าใหม่เมื่อพร้อม": "Dashboard restart is taking longer than usual — reload the page when ready",
    "ระบบจะรีสตาร์ต arch-ai-dashboard.service หลัง 1 วินาที — หน้าเว็บจะตัดชั่วครู่แล้วโหลดใหม่อัตโนมัติ": "arch-ai-dashboard.service will restart in 1 second — the page disconnects briefly and reloads automatically",
    "ไม่สามารถตั้งเวลารีสตาร์ตได้": "Could not schedule the restart",
    "ซ่อนแบนเนอร์เตือน ./install.sh จนกว่าจะมีการอัปเดตที่เปลี่ยนไฟล์ระดับระบบครั้งถัดไป": "Hide the ./install.sh warning until the next update that changes system files",
    "https://huggingface.co/user/repo/resolve/main/model-Q4_K_M.gguf หรือ .strata": "https://huggingface.co/user/repo/resolve/main/model-Q4_K_M.gguf or .strata",
    "ไฟล์แพ็ก Strata — แสดงใน Models แล้ว แต่ยังไม่ใช่โมเดล llama-swap (ต้องติดตั้ง/Prepare ผ่าน Strata backend)": "Strata pack file — listed in Models but not a llama-swap model yet (install/Prepare via the Strata backend)",
    "ไม่โหลดผ่าน llama-swap โดยตรง": "Not loaded directly by llama-swap",
    "รอ Prepare/ติดตั้ง": "Waiting for Prepare/install",
    "ลบไฟล์ .strata ออกจากดิสก์": "Delete .strata file from disk",
    "บันทึกการจับคู่ PLE/MTP แล้ว — llama-swap resync config ใหม่": "PLE/MTP pairing saved — llama-swap re-synced its config",
    "เปิดใช้": "Enable",
    "ไม่พบไฟล์ที่เลือก": "Selected file not found",
    "ไม่ได้ส่ง flag": "Flag not sent",
    "ไม่รองรับ": "Unsupported",
    "ยังไม่จับคู่กับโมเดลใด": "Not paired with any model",
    "กำลังใช้": "In use",
    "ลบไฟล์": "Delete file",
    "ยังไม่ครบ": "incomplete",
    "ครบ": "complete",
    "ดูไฟล์ .gguf / .strata": "View .gguf / .strata files",
    "ไม่พบไฟล์ .gguf / .strata ใน repo นี้": "No .gguf / .strata files in this repo",
    "repo ขาดไฟล์บางส่วน — ไม่สามารถดาวน์โหลดครบชุดได้": "Repo is missing some parts — the full set cannot be downloaded",
    "ไม่มีชื่อไฟล์ใน URL — เลือกไฟล์ .gguf / .strata จากรายการ": "No file name in the URL — pick a .gguf / .strata file from the list",
    "ออกจาก Tailscale": "Sign out of Tailscale",
    "จาก rollback": "from rollback",
    "ไม่ restart llama-swap": "no llama-swap restart",
    "ไม่ restart Dashboard": "no Dashboard restart",
    "restart llama-swap แล้ว": "llama-swap restarted",
    "ต้องรัน ./install.sh": "Run ./install.sh",
    "พื้นที่ดิสก์เหลือน้อย": "Low disk space",

    /* --- Companion / GGUF split management --- */
    "ไฟล์ Companion ถูกซ่อนจากรายการโมเดลหลัก — Draft (dspark-/draft-/eagle-/dflash-), MTP (mtp-/*-MTP-*) และ Vision (mmproj) จับคู่กับโมเดลตระกูลเดียวกันโดยอัตโนมัติ; ไฟล์ที่ยังไม่จับคู่จะแสดงที่นี่เพื่อจับคู่แบบ manual":
      "Companion files are hidden from the main model list — Draft (dspark-/draft-/eagle-/dflash-), MTP (mtp-/*-MTP-*) and Vision (mmproj) are auto-paired with models of the same family; unpaired files are shown here for manual pairing",
    "ยังไม่พบไฟล์ Companion ที่ยังไม่จับคู่": "No unpaired Companion files yet",
    "Load ตั้งค่าการโหลด/ประมาณ VRAM • ปุ่ม sliders แก้ค่าต่อโมเดล • รองรับ .gguf, .strata และ GGUF แบบแบ่งส่วน (sharded) • Draft/Vision/PLE/MTP ถูกซ่อนไว้ใน Companion panel":
      "Load configures loading and estimates VRAM • the sliders button edits per-model settings • supports .gguf, .strata and sharded GGUF • Draft/Vision/PLE/MTP are hidden in the Companion panel",
    "Companion (Draft/Vision/PLE/MTP) ที่ยังไม่ถูกจับคู่กับโมเดลหลัก — จับคู่เองได้จากรายการนี้ หรือเปิด/ปิดและเลือกรุ่นได้ใน Companion panel ของการ์ดโมเดล":
      "Companions (Draft/Vision/PLE/MTP) not paired with a main model — pair them manually here, or enable/disable and pick a variant in the model card's Companion panel",
    "บันทึก Companion แล้ว — llama-swap reload/restart ทันที": "Companion saved — llama-swap reloads/restarts immediately",
    "· ยังไม่จับคู่": "· unpaired",
    "ไม่พบไฟล์ companion ที่ยังไม่จับคู่ (missing/orphan)": "No unpaired companion files (missing/orphan)",
    "ยังไม่จับคู่กับโมเดลใด (missing / orphan)": "Unpaired (missing / orphan)",
    "PLE: ไม่รองรับ": "PLE: unsupported",
    "MTP: ไม่รองรับ": "MTP: unsupported",
    "MTP ในตัวโมเดล": "built-in MTP",
    "อัตโนมัติ (MTP ในตัวโมเดล)": "Auto (built-in MTP)",
    "เลือกโมเดลหลักเพื่อจับคู่ companion นี้": "Choose a main model to pair this companion with",
    "จับคู่": "Pair",
    "จับคู่ companion นี้กับโมเดลที่เลือก": "Pair this companion with the selected model",
    "Split GGUF parts (ซ่อนไว้ — อ้างอิง/ลบแต่ละส่วน)": "Split GGUF parts (hidden — reference/delete individual parts)",
    "ลบส่วน": "Delete part",

    /* --- Strata prepare flow --- */
    "ไม่พบงาน Prepare": "Prepare job not found",
    "ยังไม่ได้ติดตั้ง Strata — เริ่มขั้นตอนติดตั้ง Strata ก่อน": "Strata is not installed — starting the Strata installation first",
    "ยังไม่ได้ติดตั้ง Strata backend — กด “ติดตั้ง Strata” เพื่อเริ่มติดตั้ง": "Strata backend is not installed — click “Install Strata” to start",
    "ไฟล์แพ็ก Strata — กด Prepare เพื่อเตรียม run config ก่อนโหลดผ่าน llama-swap": "Strata pack file — click Prepare to build the run config before loading via llama-swap",
    "Prepare แล้ว — รอซิงก์ llama-swap หรือกด Prepare อีกครั้งเพื่อซิงก์": "Prepared — waiting for llama-swap sync, or click Prepare again to sync",
    "กำลัง Prepare": "Preparing",
    "Prepare เสร็จแล้ว": "Prepare finished",
    "Prepare ไม่สำเร็จ": "Prepare failed",
    "ต้องติดตั้ง Strata backend ก่อน": "Strata backend must be installed first",
    "กำลังเตรียมโมเดล…": "Preparing model…",
    "ยังไม่ Prepare": "Not prepared",
    "รอซิงก์ llama-swap": "Waiting for llama-swap sync",
    "Prepare แล้ว": "Prepared",
    "ติดตั้ง Strata Terminal (~/.local/bin/strata)": "Install Strata Terminal (~/.local/bin/strata)",
    "กำลัง Prepare…": "Preparing…",
    "Prepare (ซิงก์)": "Prepare (sync)",
    "Prepare ไฟล์ .strata และสร้าง run config สำหรับ llama-swap": "Prepare the .strata file and create a run config for llama-swap",
    "ยังไม่พบโมเดลใน registry — กด Refresh": "Model not found in the registry — click Refresh",

    /* --- VRAM/RAM estimate --- */
    "เทียบกับ VRAM ที่ใช้ได้": "vs usable VRAM",
    "กำลังอ่านความจุการ์ดและ RAM…": "Reading GPU/RAM capacity…",
    "พอดีกับ VRAM ที่ใช้ได้": "Fits usable VRAM",
    "ไม่ได้ใช้ RAM เพิ่ม — น้ำหนักและ KV cache อยู่บน VRAM ทั้งหมด": "No extra RAM — weights and KV cache are all on VRAM",
    "MoE model — ยังไม่เปิด CPU offload (tensors ทั้งหมดอยู่บน VRAM)": "MoE model — CPU offload is off (all tensors on VRAM)",
    "fallback heuristic (ไม่พบ metadata)": "fallback heuristic (metadata unavailable)",
    "คำนวณจาก metadata ของ GGUF (layers/heads/KV) + ขนาดไฟล์จริง": "Calculated from GGUF metadata (layers/heads/KV) + actual file size",
    "ค่าประมาณจากขนาดไฟล์ GGUF + KV cache (ไม่พบ metadata heads/layers)": "Estimated from GGUF file size + KV cache (heads/layers metadata unavailable)",

    /* --- llama-swap updater --- */
    "อัปเดต llama-swap binary เป็นเวอร์ชันล่าสุดแล้ว restart บริการ — โมเดลที่โหลดอยู่จะถูก restart":
      "Update the llama-swap binary to the latest version and restart the service — loaded models will restart",
    "ต้องมีสิทธิ์ root — ระบบจะดาวน์โหลด release ล่าสุด ตรวจ checksum และ rollback อัตโนมัติหากบริการไม่ตอบสนอง":
      "Root privileges are required — the latest release is downloaded, checksum-verified and rolled back automatically if the service does not respond",

    /* --- components page + settings tabs --- */
    "คอมโพเนนต์": "Components",
    "ทั่วไป": "General",
    "ระบบ & อัปเดต": "System & Updates",
    "ความปลอดภัย & สำรองข้อมูล": "Security & Backup",
    "โซนอันตราย": "Danger Zone",
    "หมวดการตั้งค่า": "Settings sections",
    "ตรวจสถานะและจัดการทุกคอมโพเนนต์จากแหล่งเดียว — ติดตั้ง / อัปเดต / ลบ ได้ในหน้านี้":
      "Check status and manage every component in one place — install, update or remove them here",
    "ความปลอดภัย (รหัสผ่าน & 2FA)": "Security (Password & 2FA)",
    "ข้อมูลเซสชัน / Single Admin": "Session info / Single Admin",
    ".json = ข้อมูลแดชบอร์ดทั้งหมด (มี API key hash) • .zip = config และชื่อคีย์ (ไม่มี token/hash) — Restore เขียนทับ presets/model settings/benchmarks โดยคีย์เดิมไม่เปลี่ยน":
      ".json = full dashboard data (includes API key hashes) • .zip = config and key names (no tokens/hashes) — Restore overwrites presets/model settings/benchmarks while existing keys keep working",
    "ข้อมูลแดชบอร์ด (.json)": "Dashboard data (.json)",
    "ไฟล์ config (.zip)": "Config file (.zip)",
    "ปิด/รีบูตอย่างปลอดภัย — พิมพ์คำยืนยัน ติ๊กยืนยัน แล้วยืนยันในหน้าต่างอีกครั้ง • ต้องมี sudoers จาก installer":
      "Reboot or power off safely — type the confirmation word, tick the box, then confirm in the dialog again • requires the installer sudoers rules",
    "เปิดคอมโพเนนต์": "Open components"
  };

  var EXTRA_RULES_FIRST = [
    [/^สแกนโมเดลไม่สำเร็จ: (.+)$/, function (m) { return "Model scan failed: " + m[1]; }],
    [/^บันทึก PLE\/MTP แล้ว แต่ resync llama-swap ไม่สำเร็จ: (.+)$/, function (m) { return "PLE/MTP saved, but llama-swap resync failed: " + m[1]; }],
    [/^บันทึก PLE\/MTP ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot save PLE/MTP: " + m[1]; }],
    [/^เลือกไฟล์ (.+?) ที่จะส่งให้ llama-server$/, function (m) { return "Choose the " + m[1] + " file to pass to llama-server"; }],
    [/^อัตโนมัติ(?: \((.+)\))?$/, function (m) { return "Auto" + (m[1] ? " (" + m[1] + ")" : ""); }],
    [/^(.+?) \(ไม่พบไฟล์\)$/, function (m) { return m[1] + " (file not found)"; }],
    [/^ไม่พบไฟล์ (.+?) สำหรับเปิดใช้$/, function (m) { return "No " + m[1] + " file available to enable"; }],
    [/^llama-server ไม่รองรับ flag (.+?) — จะไม่ถูกส่ง$/, function (m) { return "llama-server does not support the " + m[1] + " flag — it will not be sent"; }],
    [/^ลบ (.+?) แล้ว · คืนพื้นที่ (.+)$/, function (m) { return "Deleted " + m[1] + " · freed " + m[2]; }],
    [/^ลบไฟล์ PLE\/MTP ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot delete PLE/MTP file: " + m[1]; }],
    [/^ลบไฟล์ \.strata ไม่สำเร็จ: (.+)$/, function (m) { return "Cannot delete .strata file: " + m[1]; }],
    [/^จับคู่: (.+)$/, function (m) { return "Paired: " + m[1]; }],
    [/^⚠ ชุดไฟล์ไม่ครบ — ขาด (.+?) ส่วน(?:: (.+))?$/, function (m) { return "⚠ Incomplete file set — missing " + m[1] + " part(s)" + (m[2] ? ": " + m[2] : ""); }],
    [/^(.+?) ส่วน · (ยังไม่ครบ|ครบ)$/, function (m) { return m[1] + " part(s) · " + (m[2] === "ครบ" ? "complete" : "incomplete"); }],
    [/^ชุดไฟล์ GGUF ยังไม่ครบ — ขาด: (.+)$/, function (m) { return "GGUF file set is incomplete — missing: " + m[1]; }],
    [/^(.+?) รายการ \.gguf \/ \.strata \(รวมชุดแบ่งส่วน\) · เทียบ VRAM (.+?) GB$/, function (m) { return m[1] + " .gguf / .strata item(s) (including split sets) · vs " + m[2] + " GB VRAM"; }],
    [/^sharded · (.+?) ส่วน \(ขนาดรวม\)$/, function (m) { return "sharded · " + m[1] + " parts (total size)"; }],
    [/^⚠ repo ขาดส่วน: (.+)$/, function (m) { return "⚠ Repo is missing parts: " + m[1]; }],
    [/^ดาวน์โหลดทั้งชุด \((.+?) ส่วน\)$/, function (m) { return "Download full set (" + m[1] + " parts)"; }],
    [/^\((.+?) ส่วน\)$/, function (m) { return "(" + m[1] + " parts)"; }],
    [/^· (.+?) ส่วน$/, function (m) { return "· " + m[1] + " parts"; }],
    [/^· กำลังโหลดส่วน (.+)$/, function (m) { return "· downloading part " + m[1]; }],
    [/^ส่วน (\d+)\/(\d+)(.*)$/, function (m) { return "Part " + m[1] + "/" + m[2] + trPart(m[3]); }],
    [/^… และอีก (.+?) ไฟล์$/, function (m) { return "… and " + m[1] + " more file(s)"; }],
    [/^รีสตาร์ตแดชบอร์ดไม่สำเร็จ: (.+)$/, function (m) { return "Dashboard restart failed: " + m[1]; }],
    [/^ล้างสถานะไม่สำเร็จ: (.+)$/, function (m) { return "Could not clear status: " + m[1]; }],
    [/^มีไฟล์แก้ค้าง (.+?) ไฟล์$/, function (m) { return m[1] + " dirty file(s)"; }],
    [/^(.+?) — ต้อง commit\/stash ก่อนอัปเดต$/, function (m) { return trPart(m[1]) + " — commit/stash before updating"; }],
    [/^(.+?) · กำลังรีสตาร์ตแดชบอร์ด\.\.\.$/, function (m) { return trPart(m[1]) + " · restarting dashboard..."; }],

    /* --- Strata prepare messages --- */
    [/^Prepare (.+?) เสร็จแล้ว — พร้อมโหลดผ่าน llama-swap$/,
      function (m) { return "Prepare " + m[1] + " finished — ready to load via llama-swap"; }],
    [/^Prepare ไว้อยู่แล้ว \((.+)\)$/,
      function (m) { return "Already prepared (" + m[1] + ")"; }],
    [/^เริ่ม Prepare (.+?)…$/,
      function (m) { return "Starting Prepare " + m[1] + "…"; }],
    [/^เริ่ม Prepare ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to start Prepare: " + m[1]; }],
    [/^พร้อมโหลดผ่าน llama-swap\s*(.*)$/,
      function (m) { return "Ready to load via llama-swap" + (m[1] ? " " + m[1] : ""); }],
    [/^Prepare \((.+)\)$/,
      function (m) { return "Prepare (" + m[1] + ")"; }],

    /* --- Companion messages --- */
    [/^บันทึก Companion แล้ว แต่ resync\/restart llama-swap ไม่สำเร็จ: (.+)$/,
      function (m) { return "Companion saved, but llama-swap resync/restart failed: " + trPart(m[1]); }],
    [/^บันทึก Companion ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to save Companion: " + trPart(m[1]); }],
    [/^เลือกรุ่น\/ไฟล์ (.+?) ที่จะส่งให้ llama-server$/,
      function (m) { return "Choose the " + trPart(m[1]) + " variant/file to pass to llama-server"; }],
    [/^อัตโนมัติ ?(.*)$/,
      function (m) { return "Auto" + (m[1] ? " " + m[1] : ""); }],
    [/^ลบไฟล์ companion ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to delete companion file: " + trPart(m[1]); }],
    [/^(.+?) · ยังไม่จับคู่$/,
      function (m) { return trPart(m[1]) + " · unpaired"; }],

    /* --- GGUF split/part controls --- */
    [/^⚠ ชุดไฟล์ไม่ครบ — ขาด (.+?) ส่วน(?::?\s*(.*))?$/,
      function (m) { return "⚠ Incomplete file set — missing " + m[1] + " part(s)" + (m[2] ? ": " + m[2] : ""); }],
    [/^ลบ (.+?) ออกจากดิสก์$/,
      function (m) { return "Delete " + trPart(m[1]) + " from disk"; }],
    [/^ลบส่วน GGUF “(.+?)” \((.+?)\) ออกจากดิสก์ถาวร\?\s*ไม่สามารถกู้คืนได้$/,
      function (m) { return "Permanently delete GGUF part “" + m[1] + "” (" + m[2] + ") from disk?\n\nThis cannot be undone"; }],
    [/^ลบส่วน (.+?) แล้ว · คืนพื้นที่ (.+)$/,
      function (m) { return "Deleted part " + m[1] + " · freed " + m[2]; }],
    [/^ลบส่วน GGUF ไม่สำเร็จ: (.+)$/,
      function (m) { return "Failed to delete GGUF part: " + trPart(m[1]); }],

    /* --- VRAM/RAM estimate specs, hints, and breakdown lines --- */
    [/^ไม่พอ — ขาด (.+?) GB$/, function (m) { return "Not enough — short by " + m[1] + " GB"; }],
    [/^ใกล้เต็ม — เหลือ (.+?) GB$/, function (m) { return "Nearly full — " + m[1] + " GB left"; }],
    [/^RAM ไม่พอ — ขาด (.+?) GB$/, function (m) { return "Not enough RAM — short by " + m[1] + " GB"; }],
    [/^การ์ด (.+?) GB$/, function (m) { return "Card " + m[1] + " GB"; }],
    [/^ว่าง (.+?) GB$/, function (m) { return "Free " + m[1] + " GB"; }],
    [/^เผื่อระบบ (.+?) GB$/, function (m) { return "Reserve " + m[1] + " GB"; }],
    [/^ใช้ได้ (.+?) GB$/, function (m) { return "Usable " + m[1] + " GB"; }],
    [/^ขาด (.+?) GB$/, function (m) { return "Short " + m[1] + " GB"; }],
    [/^เหลือหลังโหลด (.+?) GB$/, function (m) { return "Left after load " + m[1] + " GB"; }],
    [/^Weights: ไฟล์ (.+?) GB → VRAM (.+?) GB · RAM (.+?) GB$/,
      function (m) { return "Weights: file " + m[1] + " GB → VRAM " + m[2] + " GB · RAM " + m[3] + " GB"; }],
    [/^KV cache: (.*?)fallback heuristic \(ไม่พบ metadata\)(.*)$/,
      function (m) { return "KV cache: " + m[1] + "fallback heuristic (metadata unavailable)" + m[2]; }],
    [/^MoE CPU offload(.*?): ~(.+?)% routed experts อยู่บน RAM$/,
      function (m) { return "MoE CPU offload" + m[1] + ": ~" + m[2] + "% of routed experts in system RAM"; }],
    [/^MoE CPU offload(?: \((.+?)\))?: ย้าย routed experts ~(.+?)% ไป System RAM · เหลือ attention\/shared\/embeddings \+ KV cache บน VRAM$/,
      function (m) { return "MoE CPU offload" + (m[1] ? " (" + m[1] + ")" : "") + ": moves ~" + m[2] + "% of routed experts to System RAM · attention/shared/embeddings + KV cache stay on VRAM"; }],
    [/^ค่าประมาณเกิน VRAM ที่ใช้ได้ \((.+?)\) — ลองลด context, ลด GPU layers หรือเปิด CPU MoE offload$/,
      function (m) { return "Estimate exceeds usable VRAM (" + m[1] + ") — try lowering context, reducing GPU layers or enabling CPU MoE offload"; }],
    [/^Flash attention: (.+?) \(ไม่มีผลต่อขนาด KV cache\)$/,
      function (m) { return "Flash attention: " + m[1] + " (does not change KV cache size)"; }]
  ];

  var EXTRA_RULES_LAST = [
    [/^(.+?) ไม่สำเร็จ: (.+)$/, function (m) { return trPart(m[1]) + " failed: " + m[2]; }],
    [/^จาก (.+)$/, function (m) { return "from " + m[1]; }]
  ];

  Object.keys(EXTRA_EXACT).forEach(function (k) { EXACT[k] = EXTRA_EXACT[k]; });
  RULES = EXTRA_RULES_FIRST.concat(RULES, EXTRA_RULES_LAST);

  var lang = "en";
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

  function trPart(s) {
    var raw = String(s == null ? "" : s);
    if (!THAI.test(raw)) return raw;
    var lead = raw.match(/^\s*/)[0];
    var tail = raw.match(/\s*$/)[0];
    var out = lookup(raw.trim());
    return out != null ? lead + out + tail : raw;
  }

  function trSuffix(s) {
    return trPart(s);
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
      lang = localStorage.getItem(STORAGE_KEY) === "th" ? "th" : "en";
    } catch (e) {
      lang = "en";
    }
    applyAll();
    document.documentElement.classList.remove("i18n-pending");
    startObserver();
  }

  var _nativeConfirm = (typeof window !== "undefined" && typeof window.confirm === "function")
    ? window.confirm.bind(window) : null;
  var _nativePrompt = (typeof window !== "undefined" && typeof window.prompt === "function")
    ? window.prompt.bind(window) : null;
  if (_nativeConfirm) {
    window.confirm = function (msg) {
      if (lang === "en") {
        var out = lookup(String(msg == null ? "" : msg));
        if (out != null) msg = out;
      }
      return _nativeConfirm(msg);
    };
  }
  if (_nativePrompt) {
    window.prompt = function (msg, def) {
      if (lang === "en") {
        var out = lookup(String(msg == null ? "" : msg));
        if (out != null) msg = out;
      }
      return arguments.length > 1 ? _nativePrompt(msg, def) : _nativePrompt(msg);
    };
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
