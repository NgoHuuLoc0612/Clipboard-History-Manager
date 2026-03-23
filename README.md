# 📋 Clipboard History Manager

A local clipboard manager that runs in your browser. Every time you copy something, it gets saved, searchable, and organized automatically — no cloud, no accounts, just your machine.

---

## What it does

- Captures everything you copy in the background
- Auto-tags content by type: URL, email, JSON, code, phone number, color, plain text
- Real-time updates via WebSocket — new clips appear instantly without refreshing
- Full-text search with fuzzy matching
- Pin important clips so they survive history cleanup
- Mark favorites, add tags, edit content
- Dashboard with usage stats and activity charts
- Keyboard-first: navigate, copy, pin, and delete without touching your mouse

---

## Requirements

- Python 3.10+
- Windows / macOS / Linux
- On **Linux**: `xclip`, `xsel`, or `wl-clipboard` (Wayland) must be installed

---

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Start the server
uvicorn server:app --reload --port 8765
```

Then open [http://localhost:8765](http://localhost:8765) in your browser.

The server starts monitoring your clipboard immediately. Anything you copy shows up in the UI in under a second.

---

## Project structure

```
├── server.py            # FastAPI server + WebSocket hub
├── clipboard_monitor.py # Background clipboard polling daemon
├── database.py          # SQLite storage layer
├── index.html           # Frontend (single file, no build step)
├── requirements.txt
└── clipboard_history.db # Created automatically on first run
```

---

## API

The server exposes a REST API if you want to script against it.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/clips` | List clips (supports `search`, `type`, `pinned_only`, `favorites_only`) |
| POST | `/api/clips` | Add a clip manually |
| PATCH | `/api/clips/:id` | Update pin, favorite, tags, or content |
| DELETE | `/api/clips/:id` | Delete a clip |
| DELETE | `/api/clips` | Bulk delete or clear history |
| GET | `/api/stats` | Usage statistics |
| GET | `/api/settings` | Current settings |
| PATCH | `/api/settings` | Update settings |
| GET | `/api/monitor/status` | Clipboard monitor status |
| POST | `/api/monitor/toggle` | Start or stop monitoring |
| WS | `/ws` | WebSocket for live updates |

### Example: add a clip via curl

```bash
curl -X POST http://localhost:8765/api/clips \
  -H "Content-Type: application/json" \
  -d '{"content": "hello world"}'
```

---

## Settings

| Setting | Default | Description |
|---------|---------|-------------|
| `max_history` | 500 | Max number of clips to keep (unpinned) |
| `dedup_enabled` | true | Skip saving identical consecutive copies |
| `auto_categorize` | true | Auto-detect content type |
| `retention_days` | 30 | Days before old clips are eligible for cleanup |

---

## Keyboard shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+F` | Focus search |
| `Ctrl+N` | Add clip manually |
| `Ctrl+C` | Copy selected clip |
| `Ctrl+P` | Pin / unpin selected |
| `Ctrl+H` | Favorite / unfavorite selected |
| `↑ / ↓` | Navigate clip list |
| `Delete` | Delete selected clip |
| `Escape` | Close modal / deselect |
| `Ctrl+1/2/3` | Switch to Clips / Dashboard / Settings |

---

## Notes

- Everything is stored locally in `clipboard_history.db` (SQLite). Nothing leaves your machine.
- Pinned clips are never deleted by auto-cleanup or "clear history".
- The monitor polls every 0.8 seconds. You can pause it from the UI or via `POST /api/monitor/toggle`.
- On Windows, clipboard reading uses `pyperclip` with a `ctypes` fallback. Make sure `pyperclip` is installed (`pip install pyperclip`).
