# receipt-printer

Self-hosted web app for a network ESC/POS receipt printer (80 mm, 576 dots).
Runs as a Dockge stack on the Pi 5 at `/opt/stacks/receipt-printer/` and is
reached at **receipt.home** through Nginx Proxy Manager.

## Pages
| Page | What it does |
|---|---|
| Dashboard | Printer status, next scheduled prints, recent prints, favorites |
| Presets | Built-in prints, plus scripts saved from the Editor. Print, Dry run, Edit code |
| Editor | Write Python, dry run with a receipt preview, run and print, save as a preset |
| Schedules | Print a preset or script on chosen days and times (Central time) |
| History | Every print attempt, with preview and reprint for the newest 200 |
| Settings | Printer IP and port (raw printing, usually 9100), test buttons |

## Files
| Path | Contents |
|---|---|
| `.env` | `APP_PASSWORD`, `SECRET_KEY` (not in the release archives) |
| `data/settings.json` | Printer address, favorites |
| `data/scripts.json` | Saved Editor scripts |
| `data/schedules.json` | Schedules and their last result |
| `data/history.jsonl`, `data/jobs/` | Print history and the printed bytes |
| `data/uploads/` | Uploaded images for the Image preset (newest 50, plus any a saved script uses) |
| `app/` | Application code (replaced on every update) |

**Back up `.env` and `data/`.** Everything else is rebuilt from the archive.

## Networking
- The container joins the external `proxy_default` network. NPM forwards
  `receipt.home` to `receipt-printer:8366`.
- No port is published on the Pi. To bypass NPM while troubleshooting,
  uncomment `ports` in `compose.yaml`.
- The container reaches the printer directly over TCP (port 9100).

## Update
```
sudo tar xzf ~/receipt-printer-<version>.tar.gz -C /opt/stacks/
cd /opt/stacks/receipt-printer && sudo docker compose up -d --build
```
Updates only rebuild this container. `.env` and `data/` are untouched.

## Editor scripts
- Run as an unprivileged `runner` account in a separate process.
- They can't see the app's password or secret key.
- They're stopped after 30 s and limited to 1 GB of memory.
- Whatever they send to `printer` is printed after they finish, with a cut
  added if missing. `print()` output goes to the output panel.
- They have internet access (for example, to fetch data).

## Image preset
- Styles: Floyd–Steinberg, Atkinson, ordered pattern, halftone, black & white.
- Sliders: brightness, contrast, dot size, width. Double-click a slider to reset it.
- The preview re-renders on every change; nothing prints until Print.
- Uploads are flattened to grayscale, upright (phone rotation), max 2000 px.
- Upload a file or paste a web address (a photo page works too: its preview image is used).
- JPG, PNG, GIF, WebP, HEIC; 25 MB max. Not schedulable.
- Previews default to approximate real size; turning that off is remembered per browser.

## Schedules
- Checked every 20 seconds.
- If the container was down at a scheduled time, the print still fires if it
  comes back within 15 minutes. Otherwise it's skipped for that day.
- Each time slot prints at most once per day.

## Troubleshooting
| Symptom | Check |
|---|---|
| 502 Bad Gateway | NPM forward host must be `receipt-printer`, port `8366`. Re-save the proxy host after rebuilds. |
| Printer offline | Settings → Test connection. Confirm the printer's IP (self-test page) and that it's reserved in the router. |
| App won't start | `sudo docker logs --tail 50 receipt-printer`. Missing `.env` values stop startup. |
