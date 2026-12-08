"""
GitBuddy CodeReview AI — Single Command Full Stack Starter
===========================================================
Sirf yeh ek command chalao:

    python start_dev.py

Yeh sab kuch automatic karta hai:
  1. ngrok start  → public HTTPS URL milta hai
  2. GitHub webhook URL auto-update  → koi manual kaam nahi
  3. Django backend start  → http://localhost:8000
  4. React frontend start  → http://localhost:5173

Ctrl+C → sab ek saath band ho jaata hai
"""

import os
import sys
import time
import json
import shutil
import signal
import ssl
import subprocess
import threading
import urllib.request
import urllib.error
from pathlib import Path

def _build_ssl_context() -> ssl.SSLContext:
    try:
        import truststore
        truststore.inject_into_ssl()
        ctx = ssl.create_default_context()
    except ImportError:
        ctx = ssl.create_default_context()
        if hasattr(ctx, "load_default_certs"):
            ctx.load_default_certs()
    return ctx

_SSL_CTX = _build_ssl_context()

def _https_open(req: urllib.request.Request, timeout: int = 15):
    return urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX)


BASE_DIR   = Path(__file__).parent
BACKEND    = BASE_DIR / "backend"
FRONTEND   = BASE_DIR / "frontend"
ENV_FILE   = BACKEND / ".env"
VENV_PY    = BACKEND / "venv" / "Scripts" / "python.exe"
MANAGE_PY  = BACKEND / "manage.py"

BACKEND_PORT        = 8000
FRONTEND_PORT       = 5173
NGROK_LOCAL_API     = "http://127.0.0.1:4040/api/tunnels"
NGROK_STARTUP_WAIT  = 5
WEBHOOK_PATH        = "/api/webhooks/github/"

CYAN   = "\033[96m"
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
BOLD   = "\033[1m"
RESET  = "\033[0m"


def c(color, msg): return f"{color}{msg}{RESET}"

def banner():
    os.system("cls" if os.name == "nt" else "clear")
    print(c(CYAN, BOLD + "╔══════════════════════════════════════════════════════╗"))
    print(c(CYAN, "║     GitBuddy CodeReview AI  —  Full Stack Starter    ║"))
    print(c(CYAN, "╚══════════════════════════════════════════════════════╝" + RESET))
    print()

def ok(msg):   print(c(GREEN,  f"  ✅  {msg}"))
def info(msg): print(c(YELLOW, f"  ⏳  {msg}"))
def err(msg):  print(c(RED,    f"  ❌  {msg}"))
def head(msg): print(c(BOLD,   f"\n  {msg}"))

def abort(msg):
    err(msg)
    sys.exit(1)

def load_env(path: Path) -> dict:
    env = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env

def save_env_key(path: Path, key: str, value: str):
    text   = path.read_text(encoding="utf-8") if path.exists() else ""
    lines  = text.splitlines()
    done   = False
    for i, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            done = True
            break
    if not done:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


banner()
env = load_env(ENV_FILE)

GITHUB_TOKEN      = env.get("GITHUB_TOKEN", "")
GITHUB_REPO       = env.get("GITHUB_REPO", "")
GITHUB_WEBHOOK_ID = env.get("GITHUB_WEBHOOK_ID", "")

if not GITHUB_TOKEN: abort("GITHUB_TOKEN .env mein nahi hai. Pehle set karo.")
if not GITHUB_REPO:  abort("GITHUB_REPO .env mein nahi hai. Example: username/repo-name")

head("Configuration")
ok(f"Repo      : {GITHUB_REPO}")
if GITHUB_WEBHOOK_ID:
    ok(f"Webhook   : #{GITHUB_WEBHOOK_ID}")
else:
    info("Webhook   : Auto-discovery / auto-create mode")


def find_ngrok() -> str:
    custom = env.get("NGROK_PATH", "")
    if custom and Path(custom).exists():
        return custom
    candidate = (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Microsoft" / "WinGet" / "Links" / "ngrok.exe"
    )
    if candidate.exists():
        return str(candidate)
    found = shutil.which("ngrok")
    return found or ""

ngrok_bin = find_ngrok()
if not ngrok_bin:
    abort("ngrok nahi mila.\n"
          "  Install karo: https://ngrok.com/download\n"
          "  Ya NGROK_PATH=C:\\path\\ngrok.exe .env mein set karo.")
ok(f"ngrok     : {ngrok_bin}")


head("ngrok start ho raha hai...")
ngrok_proc = subprocess.Popen(
    [ngrok_bin, "http", str(BACKEND_PORT)],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
info(f"ngrok warm-up: {NGROK_STARTUP_WAIT}s...")
time.sleep(NGROK_STARTUP_WAIT)


public_url = ""
for attempt in range(6):
    try:
        with urllib.request.urlopen(NGROK_LOCAL_API, timeout=5) as r:
            data = json.loads(r.read())
        for t in data.get("tunnels", []):
            if t.get("proto") == "https" and t.get("config", {}).get("addr", "").endswith(f":{BACKEND_PORT}"):
                public_url = t["public_url"].rstrip("/")
                break
        if public_url:
            break
    except Exception as e:
        info(f"Attempt {attempt+1}/6: {e}")
        time.sleep(2)

if not public_url:
    ngrok_proc.terminate()
    abort("ngrok URL nahi mila. http://127.0.0.1:4040 manually check karo.")

webhook_url = public_url + WEBHOOK_PATH
ok(f"Tunnel    : {public_url}")
ok(f"Webhook   : {webhook_url}")


head("GitHub webhook auto-update...")

def update_or_create_webhook(repo: str, hook_id: str, target_url: str, token: str):
    headers = {
        "Authorization":        f"token {token}",
        "Accept":               "application/vnd.github+json",
        "Content-Type":         "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent":           "GitBuddy-CodeReview-AI",
    }
    if not env.get("GITHUB_WEBHOOK_SECRET") or not env.get("GITHUB_WEBHOOK_ORG_ID"):
        info("Set GITHUB_WEBHOOK_SECRET and GITHUB_WEBHOOK_ORG_ID for startup webhook management.")
        return
    hook_payload = {
        "config": {
            "url": target_url,
            "content_type": "json",
            "insecure_ssl": "0",
            "secret": env["GITHUB_WEBHOOK_SECRET"],
        },
        "events": ["pull_request"],
        "active": True,
    }

    if hook_id:
        patch_url = f"https://api.github.com/repos/{repo}/hooks/{hook_id}"
        req = urllib.request.Request(
            patch_url,
            data=json.dumps(hook_payload).encode("utf-8"),
            method="PATCH",
            headers=headers,
        )
        try:
            with _https_open(req, timeout=10) as r:
                res = json.loads(r.read())
            saved = res.get("config", {}).get("url", target_url)
            ok(f"GitHub webhook updated → {saved}")
            return hook_id
        except urllib.error.HTTPError as e:
            if e.code != 404:
                info(f"Webhook update note ({e.code})")

    info("Searching for existing webhooks on repository...")
    list_url = f"https://api.github.com/repos/{repo}/hooks?per_page=30"
    req_list = urllib.request.Request(list_url, method="GET", headers=headers)
    found_hook_id = None
    try:
        with _https_open(req_list, timeout=10) as r:
            existing_hooks = json.loads(r.read())
        for h in existing_hooks:
            u = h.get("config", {}).get("url", "")
            if u == target_url:
                found_hook_id = str(h.get("id"))
                break
    except Exception as e:
        info(f"Could not list existing hooks: {e}")

    if found_hook_id:
        patch_url = f"https://api.github.com/repos/{repo}/hooks/{found_hook_id}"
        req_patch = urllib.request.Request(
            patch_url,
            data=json.dumps(hook_payload).encode("utf-8"),
            method="PATCH",
            headers=headers,
        )
        try:
            with _https_open(req_patch, timeout=10) as r:
                res = json.loads(r.read())
            saved = res.get("config", {}).get("url", target_url)
            ok(f"Discovered & updated existing webhook #{found_hook_id} → {saved}")
            save_env_key(ENV_FILE, "GITHUB_WEBHOOK_ID", found_hook_id)
            return found_hook_id
        except Exception as e:
            info(f"Failed to patch discovered hook: {e}")

    info("No matching webhook found on repo — creating a new one...")
    create_url = f"https://api.github.com/repos/{repo}/hooks"
    create_payload = {
        "name": "web",
        **hook_payload,
    }
    req_create = urllib.request.Request(
        create_url,
        data=json.dumps(create_payload).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    try:
        with _https_open(req_create, timeout=10) as r:
            res = json.loads(r.read())
        new_hook_id = str(res.get("id"))
        saved = res.get("config", {}).get("url", target_url)
        ok(f"New GitHub webhook #{new_hook_id} created successfully → {saved}")
        save_env_key(ENV_FILE, "GITHUB_WEBHOOK_ID", new_hook_id)
        return new_hook_id
    except urllib.error.HTTPError as e:
        err(f"Webhook creation skipped ({e.code})")
        info("Don't worry! You can toggle webhooks directly from the Integrations tab.")
        return None
    except Exception as e:
        err(f"Webhook creation skipped: {e}")
        return None

try:
    update_or_create_webhook(GITHUB_REPO, GITHUB_WEBHOOK_ID, webhook_url, GITHUB_TOKEN)
except Exception as e:
    err(f"Webhook configuration skipped: {e}")

save_env_key(ENV_FILE, "CURRENT_TUNNEL_URL", public_url)


head("Django backend start ho raha hai...")
django_proc = subprocess.Popen(
    [str(VENV_PY), str(MANAGE_PY), "runserver", f"0.0.0.0:{BACKEND_PORT}"],
    cwd=str(BACKEND),
)
time.sleep(2)
ok(f"Backend   : http://localhost:{BACKEND_PORT}")


head("React frontend start ho raha hai...")

npm_cmd = shutil.which("npm") or "npm"

frontend_proc = subprocess.Popen(
    [npm_cmd, "run", "dev"],
    cwd=str(FRONTEND),
    creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0,
)
time.sleep(3)
ok(f"Frontend  : http://localhost:{FRONTEND_PORT}")


print()
print(c(CYAN, "  ╔══════════════════════════════════════════════════════╗"))
print(c(CYAN, "  ║            🚀  Sab kuch chal raha hai!              ║"))
print(c(CYAN, "  ╠══════════════════════════════════════════════════════╣"))
print(c(CYAN, f"  ║  🌐 Frontend  → http://localhost:{FRONTEND_PORT}             ║"))
print(c(CYAN, f"  ║  🐍 Backend   → http://localhost:{BACKEND_PORT}             ║"))
print(c(CYAN, f"  ║  📡 Webhook   → {webhook_url[:35]}...  ║"))
print(c(CYAN, f"  ║  🔍 ngrok UI  → http://127.0.0.1:4040              ║"))
print(c(CYAN, "  ╠══════════════════════════════════════════════════════╣"))
print(c(CYAN, "  ║  Ctrl+C  →  sab band ho jayega                      ║"))
print(c(CYAN, "  ╚══════════════════════════════════════════════════════╝"))
print()


procs = [django_proc, ngrok_proc, frontend_proc]

def shutdown(sig=None, frame=None):
    print(c(YELLOW, "\n\n  🛑 Sab band kar rahe hain..."))
    for p in procs:
        if p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            else:
                p.terminate()
    print(c(GREEN, "  ✅  Sab band ho gaya. Bye! 👋"))
    sys.exit(0)

signal.signal(signal.SIGINT,  shutdown)
signal.signal(signal.SIGTERM, shutdown)

try:
    django_proc.wait()
except KeyboardInterrupt:
    shutdown()
