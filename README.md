[English](README.md) | [ภาษาไทย](README.th.md)

# arch-ai-server-dashboard

A dashboard for running local AI on a headless Arch Linux box.
Uses llama-swap and llama.cpp for GGUF models, with optional Strata support.

Tested on Arch Linux (headless) with an RTX 3060 12GB.

![Overview page](docs/screenshots/overview.png)
![Models page](docs/screenshots/models.png)
![Downloads page](docs/screenshots/downloads.png)

## Install

You need Arch Linux, a user in the `wheel` group and about 20 GB of free space (models not included).

```bash
curl -fsSL https://raw.githubusercontent.com/NiNE99410/arch-ai-server-dashboard/main/bootstrap.sh | bash
```

The bootstrap script installs `git` if needed, clones the repository to `~/arch-ai-server-dashboard` (or updates an existing checkout with `git pull --ff-only`), then runs `./install.sh`.

<details>
<summary>Alternative: manual install with git clone</summary>

```bash
sudo pacman -S --needed --noconfirm git
git clone https://github.com/NiNE99410/arch-ai-server-dashboard.git ~/arch-ai-server-dashboard
cd ~/arch-ai-server-dashboard
./install.sh
```

</details>

Then open `http://<IP>:3001/setup` to create the admin account.
Put your models in `~/.local/share/arch-local-ai/models`.

The installer makes the machine boot without a desktop. To undo that:
`sudo systemctl set-default graphical.target`

## Services

| Service | Port | |
|---|---|---|
| Dashboard | 3001 | main web UI |
| llama-swap | 1234 | OpenAI-compatible API |
| Open WebUI | 3000 | chat (optional) |
| ComfyUI | 8188 | image generation (optional) |
| Strata | 8080 | alternative backend (optional) |

Tailscale and OpenRGB are optional too.

The dashboard can load and unload models, chat, show GPU/RAM/CPU usage, download from Hugging Face, manage API keys, show logs, open a terminal and reboot or shut down the machine.

## Note

This is an experimental project and still changing.

Keep it on a trusted LAN or Tailscale. Don't port-forward it. Port 1234 has no authentication, and the dashboard includes a real terminal.
