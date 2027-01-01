"""In-house Studio: one tool for everything. Started through studio.cmd, "studio help" shows all commands.

Runs with the Python of ComfyUI. Writes only to its own folder, listens only on 127.0.0.1.
"""
import argparse
import asyncio
import contextlib
import hashlib
import html
import http.client
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jobs as J  # noqa: E402

HOME = os.path.abspath(os.environ.get("STUDIO_HOME") or os.path.dirname(HERE))
DATA = os.path.join(HOME, "data")
MODELS = os.path.join(DATA, "models")
PROJECTS = os.path.join(HOME, "projects")
LOGS = os.path.join(HOME, "logs")
PROFILE = os.path.join(HOME, "profile.json")
CHECKED = os.path.join(DATA, "checked.json")
PORT = int(os.environ.get("STUDIO_PORT", "8588"))
WINDOWS = os.name == "nt"
RESERVE_GB = float(os.environ.get("STUDIO_RESERVE_GB", "10"))         # a download always leaves this much space
LOW_DISK_GB = float(os.environ.get("STUDIO_LOW_DISK_GB", "40"))       # below this ComfyUI starts in its low-disk mode
CLIP_GB = float(os.environ.get("STUDIO_CLIP_GB", "15"))               # below this no new clip begins: Windows moves memory to the disk meanwhile
MIN_FREE_GB = float(os.environ.get("STUDIO_MIN_FREE_GB", "8"))        # below this a running job is stopped
KITCHEN = "--use-ck-attention"                                           # a third faster with Wan 2.2 on our laptop, no difference to see
LOW_DISK_SWITCHES = ["--cache-none", "--disable-pinned-memory"]
HF = (os.environ.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")                      # one connection instead of many, that gets through on weak lines too
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
# The sign-in stays in this folder. One the user already has somewhere else is only read: the library would renew it there, so it never gets that path.
OTHER_SIGN_IN = os.environ.setdefault("STUDIO_OTHER_SIGN_IN", os.path.expandvars(os.environ.pop("HF_TOKEN_PATH", "")) or os.path.join(
    os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface"), "token"))
os.environ["HF_HOME"] = os.path.join(DATA, "huggingface")
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def say(*x):
    try:
        print(*x, flush=True)
    except OSError:                                                   # nobody reads any more, as after "| head": a long run still goes on
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def read(path, otherwise=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return otherwise


def write(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    for attempt in range(20):                                         # on Windows somebody may just be reading it
        try:
            os.replace(path + ".new", path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.1)


LIST = read(os.environ.get("STUDIO_MODELS") or os.path.join(HERE, "models.json"))
FILES, ENGINES = LIST["files"], LIST["engines"]
PICTURE_ENGINES = [k for k, e in ENGINES.items() if e["kind"] == "pictures"]
CLIP_ENGINES = [k for k, e in ENGINES.items() if e["kind"] == "clips"]


def comfyui():
    """The folder with main.py: the own one, or a portable ComfyUI from "setup --comfyui"."""
    base = os.environ.get("STUDIO_COMFYUI") or (read(PROFILE) or {}).get("comfyui") or os.path.join(HOME, "comfyui")
    return os.path.join(base, "ComfyUI")


def log_run(entry):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": now(), **entry}, ensure_ascii=False) + "\n")


def now():
    return datetime.now().isoformat(timespec="seconds")


def stay_awake():
    """Windows doesn't fall asleep while this process runs. The screen may go dark, the lid has to stay open."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def clean(name):
    return re.sub(r"[^\w\-]+", "_", name, flags=re.ASCII).strip("_") or "no_name"


def free_gb(path=None):
    p = path or HOME
    while not os.path.exists(p):
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free / 1e9


class StudioError(RuntimeError):
    """Something the user can understand and change."""


# ------------------------------------------------------------------ Getting and checking model files

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(16 << 20):
            h.update(b)
    return h.hexdigest()


def place_of(d):
    return os.path.join(MODELS, d["folder"], d["name"])


def stamp(path):
    s = os.stat(path)
    return [s.st_size, int(s.st_mtime)]


def have(k):
    """Here, right size, and compared with its checksum once."""
    d = FILES[k]
    p = place_of(d)
    extra = d.get("copy_with_fixed_names")
    return os.path.exists(p) and read(CHECKED, {}).get(k) == stamp(p) and (not extra or os.path.exists(os.path.join(os.path.dirname(p), extra)))


def ready(engine):
    return all(have(k) for k in ENGINES[engine]["files"])


def fix_names(source, target):
    """One speed file for Wan names 41 parts differently from ComfyUI, they would be skipped silently. The copy has the right names, the numbers stay the same."""
    with open(source, "rb") as f:
        head = json.loads(f.read(int.from_bytes(f.read(8), "little")))
        head = {re.sub(r"^(diffusion_model\.(?:blocks\.\d+|head))\.diff_m$", r"\1.modulation.diff", n): x for n, x in head.items()}
        b = json.dumps(head, separators=(",", ":"), ensure_ascii=False).encode()
        b += b" " * (-len(b) % 8)
        with open(target + ".new", "wb") as z:
            z.write(len(b).to_bytes(8, "little") + b)
            shutil.copyfileobj(f, z, 16 << 20)
    os.replace(target + ".new", target)


def accept(k, source, link=False):
    """Compares a file with its checksum and puts it in its place. link: the same file in two places, costs no space."""
    d = FILES[k]
    if os.path.getsize(source) != d["bytes"]:
        raise ValueError(f"{d['name']}: wrong size, {os.path.getsize(source)} instead of {d['bytes']} bytes")
    say(f"  comparing the checksum of {d['name']} ...")
    if sha256(source) != d["sha256"]:
        raise ValueError(f"{d['name']}: the checksum is wrong")
    p = place_of(d)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if link:
        if os.path.exists(p):
            os.remove(p)
        try:
            os.link(source, p)
        except OSError:                                               # another drive: only a copy works
            if free_gb() < d["bytes"] / 1e9 + RESERVE_GB:
                raise StudioError(f"{d['name']} is on another drive and there is not enough space for a copy") from None
            shutil.copy2(source, p)
    elif os.path.abspath(source) != os.path.abspath(p):
        for attempt in range(10):                                     # the virus scanner holds fresh files for a moment
            try:
                os.replace(source, p)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(3)
    if d.get("copy_with_fixed_names"):
        fix_names(p, os.path.join(os.path.dirname(p), d["copy_with_fixed_names"]))
    write(CHECKED, {**read(CHECKED, {}), k: stamp(p)})
    say(f"  {'linked' if link else 'ready'}: {d['name']} ({d['bytes'] / 1e9:.1f} GB)")


def look_in(folders, d):
    """Files in the given folders that could be this one. Name first, then any file of exactly this length."""
    found = []
    for folder in folders:
        for root, _, names in os.walk(folder):
            for n in names:
                p = os.path.join(root, n)
                if n.endswith(".safetensors") and os.path.getsize(p) == d["bytes"]:
                    found.append(p)
    return sorted(found, key=lambda p: os.path.basename(p) != d["name"])


def no_access(d, code):
    page = f"https://huggingface.co/{d['repo']}"
    return StudioError(f"{d['name']}: " + (f"you are not signed in to Hugging Face, or the sign-in has ended (studio setup sign-in). The terms on {page} have to be accepted by you too" if code == 401 else
                                           f"the terms on {page} are not accepted yet for your account. Open the page, read them and accept them yourself"))


def fetch(k, patience=5, pause=10):
    """One connection, continues where it stopped, also after a restart. Gives the finished part file, not checked yet."""
    d = FILES[k]
    part = os.path.join(DATA, "download", k + ".part")
    os.makedirs(os.path.dirname(part), exist_ok=True)
    size = lambda: os.path.getsize(part) if os.path.exists(part) else 0
    token = hf_token() if d["gated"] else None
    url = f"{HF}/{d['repo']}/resolve/{d['revision']}/{d['path']}"
    misses = 0
    while (begin := size()) != d["bytes"]:
        if begin > d["bytes"]:
            os.remove(part)
            continue
        need = (d["bytes"] - begin) / 1e9 + RESERVE_GB
        if free_gb() < need:
            raise StudioError(f"Not enough disk space for {d['name']}: {free_gb():.0f} GB left, {need:.0f} GB needed")
        r = urllib.request.Request(url, headers={"User-Agent": "in-house-studio", **({"Range": f"bytes={begin}-"} if begin else {})})
        if token:
            r.add_unredirected_header("Authorization", f"Bearer {token}")   # only for Hugging Face itself, not for the server behind it
        why = "the connection ended too early"
        try:
            with urllib.request.urlopen(r, timeout=60) as a:
                with open(part, "ab" if begin and a.status == 206 else "wb") as f:
                    t = time.time()
                    while b := a.read(1 << 20):
                        f.write(b)
                        if time.time() - t > 15:
                            t = time.time()
                            progress(part_gb=round(f.tell() / 1e9, 2))
                            if free_gb() < MIN_FREE_GB:
                                raise StudioError(f"Less than {MIN_FREE_GB:.0f} GB of disk space left, the download stopped. It continues at the same place later")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise no_access(d, e.code) from None
            if e.code == 404:
                raise StudioError(f"{d['name']} is no longer at {url}") from None
            if e.code == 416:
                os.remove(part)
            why = f"Hugging Face answered {e.code}"
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError) as e:
            why = str(getattr(e, "reason", e)) or type(e).__name__
        if size() == d["bytes"]:
            break
        misses = 0 if size() > begin else misses + 1
        if misses >= patience:
            raise StudioError(f"{d['name']}: {why}. Start the same command again later, it continues at the same place")
        say(f"  interrupted at {size() / 1e9:.2f} GB ({why}), going on ...")
        time.sleep(pause if misses else min(pause, 2))
    return part


PROGRESS = {}


def progress(**new):
    PROGRESS.update(time=now(), free_gb=round(free_gb(), 1), **new)
    write(os.path.join(LOGS, "setup.json"), PROGRESS)


def b_setup(a):
    """Gets all files of the chosen engines, then tests the installation."""
    if a.what:
        return sign_in() if a.what == "sign-in" else access()
    engines = [x for x in re.split(r"[,\s]+", ",".join(a.engines or [])) if x]
    wrong = [x for x in engines if x not in ENGINES]
    if wrong or not engines:
        raise StudioError("Choose engines from: " + ", ".join(ENGINES))
    for folder in a.models_from or []:
        if not os.path.isdir(folder):
            raise StudioError(f"There is no folder {folder}")
    stay_awake()
    row = list(dict.fromkeys(k for e in engines for k in ENGINES[e]["files"]))
    PROGRESS.clear()
    errors = []

    def show(nr, k):
        progress(now=FILES[k]["name"], nr=nr + 1, of=len(row), missing_gb=round(sum(FILES[x]["bytes"] for x in row if not have(x)) / 1e9, 1), part_gb=0, errors=errors)
    for nr, k in enumerate(row):                                      # first what is already here
        d = FILES[k]
        if have(k):
            continue
        show(nr, k)
        for p in ([place_of(d)] if os.path.exists(place_of(d)) else []) + look_in(a.models_from or [], d):
            try:
                accept(k, p, link=p != place_of(d))
                break
            except (StudioError, ValueError, OSError) as e:
                say(f"  {e}, {p} is not used")
    part = lambda k: os.path.join(DATA, "download", k + ".part")
    open_gb = sum(FILES[k]["bytes"] - (os.path.getsize(part(k)) if os.path.exists(part(k)) else 0) for k in row if not have(k)) / 1e9
    if open_gb and free_gb() < open_gb + RESERVE_GB:                  # all together, before hours of downloading end at a full disk
        raise StudioError(f"Not enough disk space: {free_gb():.0f} GB left, {open_gb + RESERVE_GB:.0f} GB needed for everything that is still missing. Nothing was downloaded. Choose fewer engines or make space")
    for nr, k in enumerate(row):
        d = FILES[k]
        if have(k):
            continue
        show(nr, k)
        try:
            say(f"[{nr + 1}/{len(row)}] {d['name']} ({d['bytes'] / 1e9:.1f} GB) from {d['repo']}")
            t, file = time.time(), fetch(k)
            say(f"  {d['bytes'] / 1e6 / max(1, time.time() - t):.0f} MB/s")
            try:
                accept(k, file)
            except ValueError:
                os.remove(file)                                       # never used, next time from the beginning
                raise
        except (StudioError, ValueError, OSError) as e:
            say(f"  ERROR: {e}")
            errors.append(str(e))
    missing = [FILES[k]["name"] for k in row if not have(k)]
    progress(now=None, missing=missing, missing_gb=round(sum(FILES[k]["bytes"] for k in row if not have(k)) / 1e9, 1), errors=errors)
    if missing:
        say("Still missing: " + ", ".join(missing) + ". The same command goes on from here.")
        return 1
    import self_test
    progress(testing=True)
    try:
        problems = self_test.run(comfy=not a.no_comfyui)
    finally:
        progress(testing=False)
    if problems:
        return 1
    say("\nReady. You can now write, for example: " + ("Make three pictures of a forest growing out of an old book, warm desk lamp." if any(e in PICTURE_ENGINES for e in engines)
                                                      else "Take this picture and let fog drift through the trees."))
    return 0


def hf_token():
    """The sign-in of the studio, or one the user already has somewhere else. That one is only read."""
    from huggingface_hub import get_token
    mine = get_token()
    if mine:
        return mine
    try:
        with open(OTHER_SIGN_IN, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def ask_hub(do, *a, **k):
    """Gives the answer of Hugging Face and None, or None and the number of the error."""
    from huggingface_hub.errors import HfHubHTTPError
    try:
        return do(*a, **k), None
    except HfHubHTTPError as e:
        return None, getattr(e.response, "status_code", 0)
    except Exception as e:                                            # no connection, name not found, too slow
        raise StudioError(f"Hugging Face can't be reached ({type(e).__name__}). Check the connection and start the same command again") from None


def sign_in():
    """Sign-in to Hugging Face in the browser. Asks nothing here, shows no code here."""
    from huggingface_hub import login, whoami
    from huggingface_hub.errors import DeviceCodeError
    t = hf_token()
    if t:
        who, code = ask_hub(whoami, token=t)
        if who:
            say("Already signed in as", who["name"])
            return 0
        if code != 401:
            raise StudioError(f"Hugging Face answered {code}. Try again later")
        if os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN"):
            raise StudioError("The sign-in in the environment variable HF_TOKEN is no longer valid. Remove the variable and start the same command again")
        say("The old sign-in is no longer valid, so here is a new one.")
    import io
    import webbrowser
    opened = []

    class Catch(io.StringIO):
        def write(self, t):
            m = re.search(r"https?://\S+", t)
            if m and not opened:
                opened.append(webbrowser.open(m[0]))
                sys.__stdout__.write("Your browser opens a page of Hugging Face. Sign in there and confirm. Waiting ...\n" if opened[0] else
                                     "The browser could not be opened. Start this command in a window of your own.\n")
                sys.__stdout__.flush()
            return len(t)
    keyboard, sys.stdin = sys.stdin, io.StringIO()                    # without a keyboard the library takes the way through the browser. NUL counts as one on Windows
    try:
        with contextlib.redirect_stdout(Catch()):
            login(skip_if_logged_in=False)
    except DeviceCodeError as e:
        why = {"access_denied": "was refused", "expired_token": "took too long"}.get(str(getattr(e.error_code, "value", e.error_code)), "did not work, Hugging Face gave no usable answer")
        raise StudioError(f"The sign-in {why}. Start it again: studio setup sign-in") from None
    finally:
        sys.stdin = keyboard
    who, code = ask_hub(whoami, token=hf_token())
    if not who:
        raise StudioError(f"The sign-in did not work, Hugging Face answered {code}")
    say("Signed in as", who["name"])
    return 0


def access():
    """Checks without a download whether the terms of the engines with conditions are accepted."""
    from huggingface_hub import HfApi
    good, t = True, hf_token()
    for repo in sorted({d["repo"] for d in FILES.values() if d["gated"]}):
        if all(have(k) for k, d in FILES.items() if d["repo"] == repo):
            say(f"{repo}: the files are already here")
            continue
        code = ask_hub(HfApi().auth_check, repo, token=t)[1] if t else 401
        if code is None:
            say(f"{repo}: accepted")
            continue
        good = False
        say(f"{repo}: " + ("you are not signed in, or the sign-in has ended. First: studio setup sign-in" if code == 401 else
                           f"not accepted yet. Open https://huggingface.co/{repo}, read the terms and accept them yourself." if code in (403, 404) else
                           f"Hugging Face answered {code}. Try again later"))
    return 0 if good else 1


# ------------------------------------------------------------------ This PC

def nvidia(fields):
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"], capture_output=True, text=True,
                           timeout=10, creationflags=0x08000000 if WINDOWS else 0)
        return dict(zip(fields, [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]))
    except Exception:
        return None


def card_load():
    """Memory in use in GB and load in percent, or None."""
    g = nvidia(["memory.used", "utilization.gpu"])
    try:
        return float(g["memory.used"]) / 1024, float(g["utilization.gpu"])
    except (TypeError, ValueError):
        return None


def wait_for_card(minutes=1, at_most=20, beat=10):
    """Waits until no game and no other AI program uses the card. If nothing is calculated there for 20 minutes, it starts anyway."""
    free_since, calm_since, said = None, None, 0
    while not alive() and (load := card_load()):                      # the own ComfyUI doesn't count
        used, busy = load
        t = time.time()
        free_since = (free_since or t) if used < 3.5 and busy < 40 else None
        calm_since = (calm_since or t) if busy < 15 else None
        if free_since and t - free_since >= minutes * 60:
            return
        if calm_since and t - calm_since >= at_most * 60:
            say(f"{used:.0f} GB of the card are still in use, but nothing is calculated there. I'm starting.")
            return
        if not free_since and t - said > 900:
            say(f"{datetime.now():%H:%M} The graphics card is busy ({used:.1f} GB, {busy:.0f} percent load), probably a game or another AI program. I'm waiting.")
            said = t
        time.sleep(beat)


def on_battery():
    import psutil
    b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    return b is not None and not b.power_plugged


class Meter(threading.Thread):
    """Writes down every second how much memory is used."""

    def __init__(self):
        super().__init__(daemon=True)
        self.end, self.vram, self.ram, self.disk, self.watt, self.heat = threading.Event(), 0, 1e9, 1e9, [], 0

    def run(self):
        import psutil
        while not self.end.wait(1.0):
            g = nvidia(["memory.used", "power.draw", "temperature.gpu"])
            if g:
                try:
                    self.vram = max(self.vram, float(g["memory.used"]) / 1024)
                    self.heat = max(self.heat, float(g["temperature.gpu"]))
                    self.watt.append(float(g["power.draw"]))
                except ValueError:
                    pass
            self.ram = min(self.ram, psutil.virtual_memory().available / 2**30)
            self.disk = min(self.disk, free_gb())

    def stop(self):
        self.end.set()
        self.join(3)
        return dict(vram_max_gb=round(self.vram, 1), ram_min_free_gb=round(self.ram, 1), disk_min_free_gb=round(self.disk, 1),
                    watt=round(sum(self.watt) / len(self.watt)) if self.watt else None, degrees_max=self.heat)


# ------------------------------------------------------------------ ComfyUI

URL = f"http://127.0.0.1:{PORT}"


def ask(path, data=None, timeout=30):
    r = urllib.request.Request(URL + path, data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as a:
        t = a.read()
    return json.loads(t) if t.strip() else {}


def alive():
    try:
        return ask("/api/system_stats", timeout=3)
    except Exception:
        return None


def profile():
    p = read(PROFILE) or {}
    if "ltx" not in p:                                                # not measured yet: careful on cards with less than 12 GB
        g = nvidia(["memory.total"])
        small = bool(g) and g["memory.total"].isdigit() and int(g["memory.total"]) < 11500
        p["ltx"] = {"size": "S", "decoder": "light"} if small else {"size": "M", "decoder": "fine"}
    return {"switches": [KITCHEN], **p}


def full_power(p):
    """Windows 11 likes to move programs without a window to its slow cores. Not this one."""
    try:
        import ctypes

        class State(ctypes.Structure):
            _fields_ = [("version", ctypes.c_uint32), ("control", ctypes.c_uint32), ("state", ctypes.c_uint32)]
        z = State(1, 1, 0)
        ctypes.windll.kernel32.SetProcessInformation(ctypes.c_void_p(int(p._handle)), 4, ctypes.byref(z), ctypes.sizeof(z))
    except Exception:                                                 # only a bonus
        pass
    return p


def detached(line, folder, log):
    """Starts a program without a window that goes on even if the session that started it is closed."""
    how = dict(cwd=folder, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    if not WINDOWS:
        return subprocess.Popen(line, start_new_session=True, **how)
    no_window, own_group, leave_job = 0x08000000, 0x00000200, 0x01000000
    try:
        p = subprocess.Popen(line, creationflags=no_window | own_group | leave_job, **how)
    except OSError:                                                   # not allowed everywhere
        p = subprocess.Popen(line, creationflags=no_window | own_group, **how)
    return full_power(p)


def start(switches=None, timeout=240):
    """Starts ComfyUI invisibly and waits until it answers."""
    if alive():
        return True
    main = os.path.join(comfyui(), "main.py")
    if not os.path.exists(main):
        raise StudioError("ComfyUI is missing. First: studio setup")
    for o in ("input", "output", "temp", "user", "custom_nodes", *("models/" + x for x in sorted({d["folder"] for d in FILES.values()} | {"loras", "vae"}))):
        os.makedirs(os.path.join(DATA, o), exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    switches = list(profile()["switches"] if switches is None else switches)
    if free_gb() < LOW_DISK_GB:
        switches += [x for x in LOW_DISK_SWITCHES if x not in switches]
        say(f"Only {free_gb():.0f} GB of disk space left: ComfyUI starts in its low-disk mode, that can be slower. From {LOW_DISK_GB:.0f} GB on it runs normally.")
    line = [sys.executable, "-s", "-B", main, "--listen", "127.0.0.1", "--port", str(PORT), "--base-directory", DATA,
            "--disable-auto-launch", "--disable-metadata", "--disable-all-custom-nodes", "--offline", *os.environ.get("STUDIO_SWITCHES", "").split(), *switches]
    path = os.path.join(LOGS, "comfyui.log")
    with open(path, "ab") as log:
        log.write(f"\n===== {now()} {' '.join(switches)}\n".encode())
        log.flush()
        p = detached(line, comfyui(), log)
    write(os.path.join(DATA, "server.json"), {"pid": p.pid, "switches": switches})
    end = time.time() + timeout
    while time.time() < end and p.poll() is None:
        if alive():
            return True
        time.sleep(1)
    with open(path, encoding="utf-8", errors="replace") as f:
        last = "".join(f.readlines()[-40:])
    off()
    if KITCHEN in switches and "Kitchen attention is unavailable" in last:
        return start([x for x in switches if x != KITCHEN], timeout)
    say(last)
    raise StudioError("ComfyUI did not start. Its last lines are above.")


def ours(pid, *words):
    """The process with this number, if it is the one we started. After a restart Windows gives the same number to somebody else."""
    import psutil
    try:
        p = psutil.Process(pid)
        line = " ".join(p.cmdline()).casefold()
        return p if p.status() != psutil.STATUS_ZOMBIE and all(w.casefold() in line for w in words) else None
    except (psutil.Error, TypeError, ValueError, OSError):            # gone, or a process of Windows nobody may look at
        return None


def end_all(p, timeout):
    """The process first, otherwise it restarts what was just ended, then its helpers."""
    import psutil
    try:
        helpers = p.children(recursive=True)
    except psutil.Error:
        helpers = []
    for x in [p] + helpers:
        with contextlib.suppress(psutil.Error):                       # short helpers like nvidia-smi are sometimes gone already
            x.terminate()
    psutil.wait_procs([p], timeout=timeout)


def off():
    """Ends only the ComfyUI that this tool has started."""
    import psutil
    s = read(os.path.join(DATA, "server.json"))
    if not s:
        return False
    p = ours(s.get("pid"), DATA)
    if p:
        end_all(p, 20)
        with contextlib.suppress(psutil.Error):
            if p.is_running():
                p.kill()
    os.remove(os.path.join(DATA, "server.json"))
    return True


async def _calculate(job, timeout):
    import aiohttp
    me = f"studio-{random.getrandbits(64):x}"
    times, last, begun, looked = {}, None, None, 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10)) as s:
        async with s.ws_connect(f"ws://127.0.0.1:{PORT}/ws?clientId={me}", max_msg_size=0, heartbeat=None) as ws:
            async with s.post(URL + "/api/prompt", json={"prompt": job, "client_id": me}) as a:
                b = await a.json(content_type=None)
                if a.status != 200 or b.get("node_errors"):
                    raise StudioError("ComfyUI refused the job: " + json.dumps(b, ensure_ascii=False)[:1500])
            nr = b["prompt_id"]
            end = time.time() + timeout

            async def stop(why):
                await s.post(URL + "/api/interrupt", json={"prompt_id": nr})
                raise StudioError(why)
            while True:
                try:
                    m = await asyncio.wait_for(ws.receive(), 5)
                except asyncio.TimeoutError:
                    m = None
                t = time.time()
                if m is not None and m.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSING):
                    raise ConnectionError("ComfyUI ended the connection, it probably crashed. See logs/comfyui.log")
                if m is not None and m.type == aiohttp.WSMsgType.TEXT:
                    x = json.loads(m.data)
                    d = x.get("data") or {}
                    if d.get("prompt_id") == nr:
                        if x["type"] == "execution_start":
                            begun = t
                        if x["type"] == "executing":
                            if last:
                                times[last[0]] = times.get(last[0], 0) + t - last[1]
                            last = (d["node"], t) if d.get("node") else None
                        if x["type"] == "execution_error":
                            raise StudioError(f"{d.get('node_type')}: {d.get('exception_type')}: {str(d.get('exception_message'))[:800]}")
                        if x["type"] == "execution_interrupted":
                            raise StudioError("stopped")
                        if x["type"] == "execution_success":
                            if last:
                                times[last[0]] = times.get(last[0], 0) + t - last[1]
                            for _ in range(40):                       # the entry with the result sometimes comes a moment later
                                async with s.get(f"{URL}/api/history/{nr}") as a:
                                    h = (await a.json()).get(nr)
                                if h:
                                    return h["outputs"], times, t - (begun or t)
                                await asyncio.sleep(0.5)
                            raise StudioError("The result was not found, the file is in data/output")
                if t > end:
                    await stop(f"stopped after {timeout / 60:.0f} minutes")
                if t - looked > 5:
                    looked = t
                    if free_gb() < MIN_FREE_GB:
                        await stop(f"stopped, less than {MIN_FREE_GB:.0f} GB of disk space left")


PARTS = (("load", ("UNETLoader", "CLIPLoader", "VAELoader", "LoraLoader", "LatentUpscaleModelLoader", "FrameInterpolationModelLoader")),
         ("text", ("CLIPTextEncode",)), ("calculate", ("Sampler", "RelayVSR", "FrameInterpolate", "LTXVLatentUpsampler")),
         ("save", ("VAEDecode", "AudioVAEDecode", "VSRDecode", "CreateVideo", "SaveVideo", "SaveImage")))


def calculate(job, timeout=5400):
    """Sends a job, waits for the result and measures. Gives back the files and the numbers."""
    start()
    m = Meter()
    m.start()
    t = time.time()
    try:
        out, times, _ = asyncio.run(_calculate(job, timeout))
    finally:
        numbers = m.stop()
    parts = {g: 0.0 for g, _ in PARTS}
    for nr, z in times.items():
        for g, names in PARTS:
            if any(n in job.get(nr, {}).get("class_type", "") for n in names):
                parts[g] += z
                break
    numbers.update(seconds=round(time.time() - t, 1), parts={g: round(z, 1) for g, z in parts.items()})
    files = [os.path.join(DATA, "output", x.get("subfolder", ""), x["filename"]) for o in out.values() for x in (o.get("images") or []) if x.get("type") == "output"]
    if not files:
        raise StudioError("ComfyUI finished without a file, see logs/comfyui.log")
    return files, numbers


def put_in(path):
    """Puts a picture or video into the input of ComfyUI. The name comes from the content, nothing is overwritten."""
    if not os.path.exists(path):
        raise StudioError(f"File not found: {path}")
    name = sha256(path)[:16] + os.path.splitext(path)[1].lower()
    target = os.path.join(DATA, "input", name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if not os.path.exists(target):
        shutil.copyfile(path, target)
    return name


def project(name, *parts):
    p = os.path.join(PROJECTS, clean(name), *parts)
    os.makedirs(os.path.dirname(p) if os.path.splitext(p)[1] else p, exist_ok=True)
    return p


def put_away(source, target):
    """Moves a result to the project, never over an older one, and labels it as made with AI."""
    import look as L
    os.makedirs(os.path.dirname(target), exist_ok=True)
    stem, end = os.path.splitext(target)
    i = 2
    while os.path.exists(target):
        target = f"{stem}_v{i}{end}"
        i += 1
    shutil.move(source, target)
    return L.label_ai(target)


def text_of(value):
    """The text itself or the content of a file with @path."""
    if value and value.startswith("@"):
        with open(value[1:], encoding="utf-8-sig") as f:
            return f.read().strip()
    return value


def choose(wanted, kind):
    """The engine the user wants, or the first one that is installed."""
    row = PICTURE_ENGINES if kind == "pictures" else ["ltx", "wan", "pan2"]
    if wanted:
        if not ready(wanted):
            raise StudioError(f"{ENGINES[wanted]['name']} is not installed. studio setup --engines {wanted}")
        return wanted
    for e in row:
        if ready(e):
            return e
    raise StudioError(f"No engine for {kind} is installed yet. studio check shows what fits this PC.")


def enough_space(kind):
    need = CLIP_GB if kind == "clips" else MIN_FREE_GB + 2
    if free_gb() < need:
        raise StudioError(f"Only {free_gb():.0f} GB of disk space left. {'A clip' if kind == 'clips' else 'A picture'} needs {need:.0f} GB, because Windows moves memory to the disk meanwhile.")


# ------------------------------------------------------------------ Picture, sample, clip

def make_picture(p, name, text, seed, format="portrait", references=(), engine="zimage"):
    enough_space("pictures")
    refs = [put_in(v) for v in references]
    d, w = calculate(J.PICTURES[engine](text, seed, format, f"studio/{clean(name)}", references=refs))
    z = put_away(d[0], project(p, "pictures", f"{clean(name)}_{seed}.png"))
    log_run(dict(kind="picture", engine=engine, project=p, name=name, seed=seed, format=format, text=text, file=z, **w))
    return z, w


SMALLER = {"L": "M", "M": "S"}


def make_clip(p, name, text, seed, image=None, engine="ltx", format="portrait", seconds=5, size=None, decoder=None, end_image=None, loop=False,
              sample=False, hold=0.7, recipe="good", sound=True, timeout=5400):
    """One clip with one of the engines. If the memory is not enough, it is made once more in a smaller size."""
    enough_space("clips")
    pr = profile()["ltx"]
    size, decoder = size or pr["size"], decoder or pr["decoder"]
    b, e = put_in(image) if image else None, put_in(end_image) if end_image else None
    n = f"studio/{clean(name)}"
    while True:
        if engine == "ltx":
            g = J.ltx(text, seed, format, size, seconds, n, b, e, loop, sample, decoder, hold, sound=sound)
        elif engine == "wan":
            g = J.wan(text, seed, b, format, seconds, n, e, loop, "sample" if sample else recipe)
        else:
            g = J.pan2(text, seed, format, seconds, n, b)
        try:
            d, w = calculate(g, timeout)
            break
        except StudioError as f:
            if engine == "ltx" and size in SMALLER and re.search("OutOfMemory|out of memory|allocate", str(f), re.I):
                say(f"  Not enough memory for size {size}, I take {SMALLER[size]}")
                size = SMALLER[size]
                continue
            raise
    target = project(p, "samples" if sample else "masters", f"{clean(name)}_{engine}_{seed}{os.path.splitext(d[0])[1]}")
    if engine == "wan" and not sample:                                # larger and smoother
        d2, w2 = calculate(J.wan_finish(put_in(d[0]), n + "_large"), timeout)
        os.remove(d[0])
        d = d2
        w = {**w, "seconds": round(w["seconds"] + w2["seconds"], 1), "finishing_s": w2["seconds"], "vram_max_gb": max(w["vram_max_gb"], w2["vram_max_gb"]),
             "ram_min_free_gb": min(w["ram_min_free_gb"], w2["ram_min_free_gb"]), "disk_min_free_gb": min(w["disk_min_free_gb"], w2["disk_min_free_gb"])}
    z = put_away(d[0], target)
    log_run(dict(kind="sample" if sample else "clip", engine=engine, project=p, name=name, seed=seed, format=format, size=size if engine == "ltx" else None,
                 length=seconds, decoder=decoder if engine == "ltx" else None, recipe=recipe if engine == "wan" else None, text=text, file=z, **w))
    return z, w


def finish(p, master, look="cinema", format="portrait", grain=1.0, strength=1.0, loop=False, silent=False):
    import look as L
    stem = os.path.splitext(os.path.basename(master))[0]
    z = project(p, "finished", f"{stem}_{look}.mp4")
    return z, L.clip(master, z, look, format, grain, strength, loop=loop, silent=silent)


def make_sheet(p, name, files):
    import look as L
    titles, numbers = [], []
    for d in files:
        m = {} if d.lower().endswith((".png", ".jpg")) else L.measure(d)
        numbers.append(m)
        titles.append(os.path.basename(d) + (("   LOOK CLOSELY: " + ", ".join(m["warnings"])) if m.get("warnings") else ""))
    return L.sheet(files, project(p, "sheets", f"{clean(name)}_{datetime.now():%H%M%S}.jpg"), titles=titles), numbers


def picture_sheet(p, name, files, numbers=None):
    """All start pictures of a scene next to each other, with the number for "studio pick"."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(os.path.join(HERE, "font", "InterDisplay-SemiBold.otf"), 54)
    h = 900
    b = [x.resize((round(x.width * h / x.height), h), Image.LANCZOS) for x in (Image.open(d).convert("RGB") for d in files)]
    g = Image.new("RGB", (sum(x.width + 8 for x in b), h), (14, 14, 16))
    x0 = 0
    for i, x in enumerate(b):
        g.paste(x, (x0, 0))
        ImageDraw.Draw(g).text((x0 + 22, 12), str(numbers[i] if numbers else i), font=font, fill="white", stroke_width=4, stroke_fill="black")
        x0 += x.width + 8
    z = project(p, "sheets", f"pictures_{clean(name)}_{datetime.now():%H%M%S}.jpg")
    g.save(z, quality=90)
    return z


def seeds(a):
    return a.seed if a.seed else [random.randrange(1, 2**31) for _ in range(a.count)]


def warn_if_busy():
    load = None if alive() else card_load()
    if load and (load[0] > 3.5 or load[1] > 40):
        say(f"The graphics card is busy ({load[0]:.1f} GB, {load[1]:.0f} percent load), probably a game or another AI program. This will be slow or stop.")
    if on_battery():
        say("Running on battery. Plug in the power supply, the card is much slower without it.")


def b_picture(a):
    engine = choose(a.engine or ("flux" if a.reference else None), "pictures")
    warn_if_busy()
    done = []
    for s in seeds(a):
        z, w = make_picture(a.project, a.name, text_of(a.text), s, a.format, a.reference or (), engine)
        say(f"{z}  ({w['seconds']} s, {ENGINES[engine]['name']})")
        done.append(z)
    say("Sheet:", picture_sheet(a.project, a.name, done))


def b_clip(a, sample):
    engine = choose(a.engine, "clips")
    warn_if_busy()
    done = []
    for s in seeds(a):
        z, w = make_clip(a.project, a.name, text_of(a.text), s, a.image, engine, a.format, a.seconds, a.size, a.decoder, a.end_image, a.loop, sample, a.hold, a.recipe, not a.silent)
        say(f"{z}  ({w['seconds']} s, {ENGINES[engine]['name']}, graphics memory up to {w['vram_max_gb']} GB, at least {w['ram_min_free_gb']} GB memory and {w['disk_min_free_gb']} GB disk space left)")
        done.append(z)
        if not sample:
            v, i = finish(a.project, z, a.look, a.format, a.grain, loop=a.loop, silent=a.silent)
            say("Finished:", v, json.dumps(i))
    b, m = make_sheet(a.project, a.name, done)
    say("Sheet:", b)
    for z, x in zip(done, m):
        say(" ", os.path.basename(z), json.dumps(x, ensure_ascii=False))


def b_compare(a):
    """The same start picture and the same scene with every engine, then side by side."""
    import look as L
    engines = a.engines or [e for e in ("ltx", "wan", "pan2") if ready(e) and (e != "pan2" or a.text_pan)]
    if len(engines) < 2:
        raise StudioError("To compare, at least two engines for clips have to be installed. PAN 2 also needs its own description (--text-pan)")
    warn_if_busy()
    done, titles = [], []
    for m in engines:
        t = text_of(a.text_pan) if m == "pan2" else text_of(a.text)
        if not t:
            say("PAN 2 needs its own description (--text-pan), I leave it out")
            continue
        try:
            z, w = make_clip(a.project, a.name + "_compare", t, a.seed[0] if a.seed else 7, a.image, choose(m, "clips"), a.format, a.seconds, timeout=a.limit * 60)
        except (StudioError, ConnectionError, ValueError) as e:
            say(f"{m}: {e}")
            off()
            continue
        v, _ = finish(a.project, z, a.look, a.format)
        say(f"{ENGINES[m]['name']}: {w['seconds']} s, {v}")
        done.append(v)
        titles.append(f"{ENGINES[m]['name']}   {w['seconds'] / 60:.1f} min")
    if len(done) < 2:
        return 1
    say("Side by side:", L.side_by_side(done, titles, project(a.project, "sheets", f"{clean(a.name)}_compare.mp4")))


def b_film(a):
    import look as L
    say(json.dumps(L.film(read(a.plan) or missing(a.plan), os.path.dirname(os.path.abspath(a.plan))), ensure_ascii=False))


def missing(path):
    raise StudioError(f"File not found: {path}")


def b_look(a):
    say(json.dumps(finish(a.project, a.file, a.look, a.format, a.grain, a.strength, a.loop), ensure_ascii=False))


# ------------------------------------------------------------------ Measuring

MEASURE_TEXT = ("Use the provided start image as the first frame. Steam rises slowly from the cup. The camera glides slowly and smoothly forward. "
                "Sound: quiet room, no music, no voices.")
SWITCHES = {
    "standard": [KITCHEN],
    "disk": [KITCHEN, "--fast-disk"],
    "plain": [],
    "everything": [KITCHEN, "--fast-disk", "--fast", "fp16_accumulation", "cublas_ops", "autotune", "diffusion_graphs"],
}


def example_picture():
    """A start picture for measuring: the first frame of a clip from this repository."""
    import look as L
    from PIL import Image
    z = os.path.join(DATA, "example.png")
    if not os.path.exists(z):
        os.makedirs(DATA, exist_ok=True)
        Image.fromarray((next(L.frames(os.path.join(os.path.dirname(HERE), "media", "cup_ltx.mp4"))) * 255).round().astype("uint8")).save(z)
    return z


def likeness(a, b):
    """How close two clips are, in decibels. 99 = the same."""
    import look as L
    import numpy as np
    x, y = (np.stack([f[::4, ::4] for f in L.frames(d, rate=6)]) for d in (a, b))
    n = min(len(x), len(y))
    f = float(((x[:n] - y[:n]) ** 2).mean())
    return 99.0 if f < 1e-9 else round(float(-10 * np.log10(f)), 1)


def fastest(seconds):
    """The fastest setting, but only if it is clearly faster: the same clip took 60 to 72 seconds from run to run on our laptop."""
    best = min(seconds, key=seconds.get)
    return "standard" if "standard" in seconds and seconds[best] > 0.85 * seconds["standard"] else best


def b_measure(a):
    """Tries settings and sizes with LTX-2.5 on this PC and remembers the best. Keeps to the time it gets."""
    choose("ltx", "clips")
    stay_awake()
    wait_for_card()
    low = free_gb() < LOW_DISK_GB
    if low:
        say(f"Less than {LOW_DISK_GB:.0f} GB of disk space left. The result only counts for the low-disk mode. Measure again when there is more space.")
    image = a.image or example_picture()
    p, begin, last = "measure", time.time(), 0
    took = lambda: time.time() - begin
    res = {"time": now(), "free_gb": round(free_gb(), 1), "switches": {}, "sizes": {}}
    path = os.path.join(LOGS, f"measure_{datetime.now():%Y%m%d_%H%M}.json")
    first, warm_ones = None, []
    for name in a.switches or [x for x in SWITCHES if x != "plain"]:     # this test runs LTX-2.5 and would not see what Wan 2.2 loses without the switch
        if first and took() + last > 0.55 * a.at_most * 60:
            res["switches"][name] = {"left_out": "no time"}
            continue
        off()
        say(f"\n== {name}: {' '.join(SWITCHES[name]) or 'no switches'}")
        t0 = time.time()
        try:
            start(SWITCHES[name])
            cold = make_clip(p, f"cold_{name}", MEASURE_TEXT, 11, image, "ltx", seconds=3, size="S", decoder="fine", timeout=2400)
            warm = make_clip(p, f"warm_{name}", MEASURE_TEXT, 12, image, "ltx", seconds=3, size="S", decoder="fine", timeout=2400)
        except (StudioError, ConnectionError) as e:
            res["switches"][name] = {"error": str(e)[:600]}
            say("  does not work:", str(e)[:300])
            continue
        last = time.time() - t0
        first = first or warm[0]
        warm_ones.append(warm[0])
        res["switches"][name] = {"cold_s": cold[1]["seconds"], "warm_s": warm[1]["seconds"], "parts": warm[1]["parts"], "vram_max_gb": warm[1]["vram_max_gb"],
                                 "ram_min_free_gb": warm[1]["ram_min_free_gb"], "like_the_first_db": likeness(first, warm[0])}
        say("  ", json.dumps(res["switches"][name]))
        write(path, res)
    if len(warm_ones) > 1:
        say("Sheet to compare:", make_sheet(p, "switches", warm_ones)[0])   # same seed, the pictures have to look equally good
    good = {n: w for n, w in res["switches"].items() if "warm_s" in w and w["like_the_first_db"] >= 22}
    if not good:
        raise StudioError("No setting worked, see " + path)
    best = fastest({n: w["warm_s"] for n, w in good.items()})
    say(f"\nBest setting: {best}")
    off()
    last = 0
    for size, sec, part in (("S", 5, "fine"), ("M", 5, "fine"), ("M", 5, "light"), ("L", 5, "fine"), ("L", 5, "light"), ("M", 10, "fine")):
        name = f"{size}_{sec}s_{part}"
        if a.short and (size == "L" or sec == 10):
            continue
        if res["sizes"] and took() + last > a.at_most * 60:
            res["sizes"][name] = {"left_out": "no time"}
            continue
        t0 = time.time()
        try:
            start(SWITCHES[best])
            z, w = make_clip(p, name, MEASURE_TEXT, 21, image, "ltx", seconds=sec, size=size, decoder=part, timeout=3600)
            with open(os.path.join(LOGS, "runs.jsonl"), encoding="utf-8") as f:
                real = json.loads(f.readlines()[-1])["size"]
            res["sizes"][name] = {"seconds": w["seconds"], "parts": w["parts"], "vram_max_gb": w["vram_max_gb"], "ram_min_free_gb": w["ram_min_free_gb"], "real_size": real}
        except (StudioError, ConnectionError) as e:
            res["sizes"][name] = {"error": str(e)[:600]}
            off()
        last = time.time() - t0
        say(f"{name}: {json.dumps(res['sizes'][name])}")
        write(path, res)
    write(path, res)
    size, part = "S", "light"
    for s in ("S", "M", "L"):                                         # the largest size that stays within the wanted time
        for t in ("light", "fine"):
            w = res["sizes"].get(f"{s}_5s_{t}", {})
            if w.get("real_size") == s and w["seconds"] <= a.minutes * 60:
                size, part = s, t
    g = nvidia(["driver_version"]) or {}
    write(PROFILE, {**(read(PROFILE) or {}), "measured_on": res["time"], "switches": SWITCHES[best], "switches_name": best, "ltx": {"size": size, "decoder": part},
                    "low_disk_mode": low, "seconds": {n: w.get("seconds") for n, w in res["sizes"].items()}, "driver": g.get("driver_version")})
    off()
    say(f"\nRemembered: {best}, size {size}, decoder {part}. Everything in {path}")


# ------------------------------------------------------------------ Overnight

def clock(until):
    """"07:30" becomes the next moment with this time."""
    h, m = map(int, until.split(":"))
    z = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    return z if z > datetime.now() else z + timedelta(days=1)


def b_night(a):
    """Works through a list of scenes: first all pictures, then all clips in turn. One mistake doesn't stop the night."""
    plan = read(a.plan) or missing(a.plan)
    folder = os.path.dirname(os.path.abspath(a.plan))
    p = plan["project"]
    end = clock(a.until) if a.until else None
    if on_battery():
        raise StudioError("The power supply is missing, so I don't start.")
    path = lambda x: x if os.path.isabs(x) else os.path.join(folder, x)
    clip_engines = lambda sc: [a.engine] if a.engine else sc.get("engines") or [choose(None, "clips")]
    if a.only != "clips" and any(not sc.get("image") and sc.get("image_text") for sc in plan["scenes"]):
        for sc in plan["scenes"]:
            sc.setdefault("image_engine", choose(None, "pictures"))
            choose(sc["image_engine"], "pictures")
    if a.only != "pictures":
        for e in sorted({e for sc in plan["scenes"] for e in clip_engines(sc)}):
            choose(e, "clips")
    state_file = project(p, "night.json")
    state = read(state_file, {"pictures": {}, "clips": {}, "errors": []})
    stay_awake()
    wait_for_card()
    low = []

    def late():
        """Time is up, or the disk gets too full: then no new clip begins."""
        if end is not None and datetime.now() >= end:
            return True
        if a.only != "pictures" and free_gb() < CLIP_GB:
            if not low:
                low.append(1)
                say(f"Only {free_gb():.0f} GB of disk space left, I don't begin a new clip. With more space the same command goes on.")
                state["errors"].append(f"{datetime.now():%H:%M} stopped, {free_gb():.0f} GB of disk space left")
                write(state_file, state)
            return True
        return False

    def attempt(what, do):
        for _ in (1, 2):
            try:
                return do()
            except Exception as e:                                    # crash, memory, time: restart, once more, go on
                say(f"  {what}: {type(e).__name__}: {str(e)[:300]}")
                state["errors"].append(f"{datetime.now():%H:%M} {what}: {type(e).__name__}: {str(e)[:300]}")
                write(state_file, state)
                off()
                time.sleep(5)
        return None

    try:
        for sc in plan["scenes"]:
            if a.only == "clips" or sc.get("image") or not sc.get("image_text"):
                continue
            for i in range(sc.get("images", 1)):
                k = f"{sc['name']}#{i}"
                if k in state["pictures"] or late():
                    continue
                s = sc.get("image_seed", 100) + i
                e = attempt(f"picture {k}", lambda: make_picture(p, sc["name"], sc["image_text"], s, plan.get("format", "portrait"), [path(x) for x in sc.get("references", [])], sc["image_engine"]))
                if e:
                    state["pictures"][k] = e[0]
                    write(state_file, state)
                    say(f"{datetime.now():%H:%M} picture {k} ({e[1]['seconds']} s)")
        row = []
        for m in ("ltx", "wan", "pan2"):                              # sorted by engine, so it doesn't reload all the time
            here = [(v, qi, nr, sc) for nr, sc in enumerate(plan["scenes"]) if a.only != "pictures" and m in clip_engines(sc) and (m != "pan2" or sc.get("pan_text"))
                    for v in range(sc.get("variants", 2)) for qi in ([0] if sc.get("image") else sc.get("pick", range(sc.get("images", 1))))]
            row += [(m, *x) for x in sorted(here, key=lambda x: x[:3])]   # in turn: if the night is too short, every scene still has a clip
        for m, v, qi, nr, sc in row:
            q = path(sc["image"]) if sc.get("image") else state["pictures"].get(f"{sc['name']}#{qi}")
            k = f"{sc['name']}#{qi}/{m}/{v}"
            if (sc.get("image_text") and not q) or k in state["clips"] or late():
                continue
            text = json.dumps(sc["pan_text"], ensure_ascii=False) if m == "pan2" else sc["text"]
            s = sc.get("seed", 1000) + v
            t0 = time.time()

            def shoot():
                z, w = make_clip(p, f"{sc['name']}_{qi}", text, s, q, m, plan.get("format", "portrait"), sc.get("seconds", 5), sc.get("size"), sc.get("decoder"),
                                 path(sc["end_image"]) if sc.get("end_image") else None, sc.get("loop", False), False, sc.get("hold", 0.7), sc.get("recipe", "good"))
                f, i = finish(p, z, sc.get("look", plan.get("look", "cinema")), plan.get("format", "portrait"), plan.get("grain", 1.0), loop=sc.get("loop", False))
                return dict(master=z, finished=f, seconds=w["seconds"], engine=m, seed=s, scene=sc["name"], **i)
            e = attempt(f"clip {k}", shoot)
            if e:
                state["clips"][k] = e
                write(state_file, state)
                say(f"{datetime.now():%H:%M} clip {k} finished after {(time.time() - t0) / 60:.1f} min")
    finally:
        state["end"] = now()
        write(state_file, state)
        off()
        sum_up(p, state, a.only == "pictures")
    say(f"{len(state['pictures'])} pictures, {len(state['clips'])} clips, {len(state['errors'])} errors.")


def b_pick(a):
    """Decides with which start pictures a list goes on: studio pick list.json cup=2 city=0,1 street=none"""
    plan = read(a.plan) or missing(a.plan)
    state = read(project(plan["project"], "night.json"), {"pictures": {}})
    names = {sc["name"]: sc for sc in plan["scenes"]}
    for w in a.pick:
        name, _, numbers = w.partition("=")
        if name not in names:
            raise StudioError(f"There is no scene called {name}. There are: {', '.join(names)}")
        nr = [] if numbers == "none" else [int(x) for x in numbers.split(",")]
        wrong = [i for i in nr if f"{name}#{i}" not in state["pictures"]]
        if wrong:
            raise StudioError(f"{name} has no picture with the number {wrong[0]}")
        names[name]["pick"] = nr
    if a.variants:
        for sc in plan["scenes"]:
            sc["variants"] = a.variants
    write(a.plan, plan)
    say("Remembered:", ", ".join(f"{n}: {sc['pick'] if 'pick' in sc else 'own picture' if sc.get('image') else 'all'}" for n, sc in names.items()))


def sum_up(p, state, pictures=False):
    """Sheets and overview of everything that is finished so far."""
    if pictures:
        by = {}
        for k, b in state["pictures"].items():
            if os.path.exists(b):
                by.setdefault(k.rsplit("#", 1)[0], []).append((k.rsplit("#", 1)[1], b))
        for n, l in by.items():
            say("Sheet:", picture_sheet(p, n, [b for _, b in l], [i for i, _ in l]))
        return
    done = [c["finished"] for c in state["clips"].values() if os.path.exists(c["finished"])]
    for i in range(0, len(done), 8):
        say("Sheet:", make_sheet(p, f"night_{i // 8 + 1}", done[i:i + 8])[0])
    if done:
        say("Overview:", overview(p, state))


def overview(p, state):
    """One page with all clips of the night, to look through at breakfast."""
    z = project(p, "overview.html")
    tiles = []
    for k, c in state["clips"].items():
        v = html.escape(os.path.relpath(c["finished"], os.path.dirname(z)).replace("\\", "/"))
        tiles.append(f'<figure><video src="{v}" loop muted playsinline controls preload="metadata" onmouseenter="this.play()" onmouseleave="this.pause()"></video>'
                     f'<figcaption>{html.escape(k)}<br><small>{c["seconds"] / 60:.1f} min, seed {c["seed"]}</small></figcaption></figure>')
    errors = "".join(f"<li>{html.escape(f)}</li>" for f in state["errors"])
    with open(z, "w", encoding="utf-8") as f:
        f.write(f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{html.escape(p)}</title><style>'
                "body{background:#0e0e10;color:#eee;font:16px system-ui;margin:24px}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:18px}"
                "figure{margin:0}video{width:100%;border-radius:8px;background:#000}figcaption{padding:6px 2px}small{color:#9a9aa2}</style>"
                f"<h1>{html.escape(p)}</h1><p>{len(tiles)} clips. Move the mouse over one to play it, sound is in the bar below.</p><main>{''.join(tiles)}</main>"
                + (f"<h2>Errors</h2><ul>{errors}</ul>" if errors else "") + "</html>")
    return z


# ------------------------------------------------------------------ Background

BACKGROUND = ("setup", "measure", "night")


def in_background(command, arguments):
    """Starts the same command detached. It goes on even if the window or the session is closed."""
    if running(command):
        say(f"{command} is already running.")
        return 0
    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, f"{command}.log")
    with open(path, "ab") as log:
        p = detached([sys.executable, "-s", "-B", os.path.abspath(__file__), *arguments], HOME, log)
    write(os.path.join(LOGS, f"{command}.pid.json"), {"pid": p.pid, "since": now()})
    say(f"{command} is running in the background. Log: {path}")
    return 0


def running(command):
    m = read(os.path.join(LOGS, f"{command}.pid.json"))
    return ours(m.get("pid"), os.path.abspath(__file__), command) if m else None


@contextlib.contextmanager
def noted(command):
    """Writes down that a long command is running, also without --background: it can't run twice then, and --stop finds it."""
    path = os.path.join(LOGS, f"{command}.pid.json")
    write(path, {"pid": os.getpid(), "since": now()})
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            if (read(path) or {}).get("pid") == os.getpid():
                os.remove(path)


def halt(command):
    """Stops setup, measuring or the night. The next start goes on from there."""
    p = running(command)
    if not p:
        say(f"{command} is not running.")
        return 0
    end_all(p, 10)
    with contextlib.suppress(OSError):
        os.remove(os.path.join(LOGS, f"{command}.pid.json"))
    if command != "setup":
        off()
    say(f"{command} stopped. The same command goes on from here.")
    return 0


def b_wait(a):
    """Waits until an engine is installed, a background run ends or the card is free. Meant for Claude Code as a background command: it reports when it ends."""
    stay_awake()
    since = time.time()
    if a.what == "card":
        wait_for_card()
        say("The graphics card is free.")
        return 0
    while True:
        if a.what in ENGINES:
            s = read(os.path.join(LOGS, "setup.json")) or {}
            if ready(a.what) and not (running("setup") and s.get("testing")):      # the self-test uses ComfyUI itself, that takes a minute
                say(f"{ENGINES[a.what]['name']} is complete and checked.")
                return 0
            if not running("setup"):
                say(f"{ENGINES[a.what]['name']} is not complete and nothing is being downloaded. See logs/setup.log")
                return 1
        elif not running(a.what):
            say(f"{a.what} has ended. See logs/{a.what}.log")
            return 0
        if time.time() - since > a.at_most * 60:
            say(f"{a.what}: not there yet. Start the same command once more.")
            b_status(None)
            return 3
        time.sleep(a.beat)


def b_status(_):
    """Short overview in between."""
    say("Installed:", ", ".join(e["name"] for k, e in ENGINES.items() if ready(k)) or "no engine yet")
    say("ComfyUI:", "running" if alive() else "off", f"| free disk space: {free_gb():.0f} GB")
    for b in BACKGROUND:
        if running(b):
            say(f"{b}: running")
    s = read(os.path.join(LOGS, "setup.json"))
    if s and (running("setup") or s.get("missing")):
        say("Setup:", json.dumps(s, ensure_ascii=False))
    for f in sorted(os.listdir(PROJECTS)) if os.path.isdir(PROJECTS) else []:
        n = read(os.path.join(PROJECTS, f, "night.json"))
        if n:
            say(f"{f}: {len(n['pictures'])} pictures, {len(n['clips'])} clips, {len(n['errors'])} errors")
    p = read(PROFILE) or {}
    if "measured_on" in p:
        say(f"Measured on {p['measured_on'][:10]}: {p['switches_name']}, size {p['ltx']['size']}, decoder {p['ltx']['decoder']}" + (" (in the low-disk mode, measure again with more space)" if p.get("low_disk_mode") and free_gb() >= LOW_DISK_GB else ""))
    return 0


# ------------------------------------------------------------------ Commands

def main(argv=None):
    import importlib.util
    looks = ("cinema", "night", "warm", "clear", "neutral")
    p = argparse.ArgumentParser(prog="studio", description="In-house Studio", allow_abbrev=False)
    u = p.add_subparsers(dest="command", required=True, metavar="command")
    s = u.add_parser("setup", help="get engines, sign-in, access", allow_abbrev=False)
    s.add_argument("what", nargs="?", choices=("sign-in", "access"))
    s.add_argument("--engines", nargs="*", help=", ".join(ENGINES))
    s.add_argument("--models-from", action="append", help="folder with model files you already have, they are linked")
    s.add_argument("--no-comfyui", action="store_true", help=argparse.SUPPRESS)

    def common(s, clip=False):
        s.add_argument("--project", default="first")
        s.add_argument("--name", default="scene")
        s.add_argument("--text", required=True, help="description in English or @file")
        s.add_argument("--format", default="portrait", choices=J.FORMATS)
        s.add_argument("--count", type=int, default=1)
        s.add_argument("--seed", type=int, nargs="*")
        if clip:
            s.add_argument("--image", help="start picture")
            s.add_argument("--end-image")
            s.add_argument("--loop", action="store_true")
            s.add_argument("--engine", choices=CLIP_ENGINES)
            s.add_argument("--seconds", type=float, default=5)
            s.add_argument("--size", choices=("S", "M", "L"))
            s.add_argument("--decoder", choices=("fine", "light"))
            s.add_argument("--hold", type=float, default=0.7, help="how tightly the clip sticks to the start picture")
            s.add_argument("--recipe", default="good", choices=list(J.WAN_RECIPES))
            s.add_argument("--look", default="cinema", choices=looks)
            s.add_argument("--grain", type=float, default=1.0)
            s.add_argument("--silent", action="store_true")
    s = u.add_parser("picture", help="start pictures", allow_abbrev=False)
    common(s)
    s.add_argument("--reference", nargs="*", help="up to ten pictures, so a subject stays the same (FLUX.3 Klein)")
    s.add_argument("--engine", choices=PICTURE_ENGINES)
    common(u.add_parser("sample", help="quick samples at half size", allow_abbrev=False), True)
    common(u.add_parser("shoot", help="finished clip with its look", allow_abbrev=False), True)
    s = u.add_parser("compare", help="all engines with the same start picture", allow_abbrev=False)
    common(s, True)
    s.add_argument("--engines", nargs="*", choices=CLIP_ENGINES)
    s.add_argument("--text-pan", help="the same scene for PAN 2, as JSON or @file")
    s.add_argument("--limit", type=float, default=60, help="minutes for each engine")
    s = u.add_parser("film", help="cut list to film", allow_abbrev=False)
    s.add_argument("plan")
    s = u.add_parser("look", help="colour a master again", allow_abbrev=False)
    s.add_argument("file")
    s.add_argument("--project", default="first")
    s.add_argument("--look", default="cinema", choices=looks)
    s.add_argument("--format", default="portrait", choices=J.FORMATS)
    s.add_argument("--grain", type=float, default=1.0)
    s.add_argument("--strength", type=float, default=1.0)
    s.add_argument("--loop", action="store_true")
    s = u.add_parser("measure", help="find the best settings for this PC", allow_abbrev=False)
    s.add_argument("--image")
    s.add_argument("--switches", nargs="*", choices=list(SWITCHES))
    s.add_argument("--minutes", type=float, default=12, help="a clip of 5 seconds may take this long")
    s.add_argument("--short", action="store_true")
    s.add_argument("--at-most", type=float, default=90, help="minutes for everything")
    s = u.add_parser("night", help="work through a list of scenes", allow_abbrev=False)
    s.add_argument("plan", nargs="?")
    s.add_argument("--until", help="nothing new begins after this time, for example 07:30")
    s.add_argument("--only", choices=("pictures", "clips"))
    s.add_argument("--engine", choices=CLIP_ENGINES, help="all scenes with this engine")
    s = u.add_parser("pick", help="choose the start pictures a list goes on with", allow_abbrev=False)
    s.add_argument("plan")
    s.add_argument("pick", nargs="*", help="scene=number, scene=0,2 or scene=none")
    s.add_argument("--variants", type=int, help="clips for each picture")
    u.add_parser("status", help="what is installed, what is running")
    s = u.add_parser("wait", help="wait until something is ready", allow_abbrev=False)
    s.add_argument("what", choices=[*ENGINES, *BACKGROUND, "card"])
    s.add_argument("--at-most", type=float, default=110, help="minutes, then waiting ends by itself")
    s.add_argument("--beat", type=float, default=15, help=argparse.SUPPRESS)
    u.add_parser("off", help="end ComfyUI and free the graphics card")
    u.add_parser("help", help="this overview")
    for n in BACKGROUND:
        u.choices[n].add_argument("--background", action="store_true", help="go on even if this window is closed")
        u.choices[n].add_argument("--stop", action="store_true", help="stop the one in the background")
    argv = sys.argv[1:] if argv is None else argv
    a = p.parse_args(argv)
    if a.command == "help":
        say("".join(f"  studio {x.dest:<9} {x.help}\n" for x in u._choices_actions if x.dest not in ("help", "setup")) + "\n  studio <command> --help   shows the options\n")
        return 0
    try:
        if getattr(a, "stop", False):
            return halt(a.command)
        if a.command == "night" and not a.plan:
            raise StudioError("Which list? studio night list.json, the pattern is scenes/example_list.json")
        if getattr(a, "background", False):
            return in_background(a.command, [x for x in argv if x != "--background"])
        do = {"setup": b_setup, "picture": b_picture, "sample": lambda a: b_clip(a, True), "shoot": lambda a: b_clip(a, False), "compare": b_compare, "film": b_film, "look": b_look,
              "measure": b_measure, "night": b_night, "pick": b_pick, "status": b_status, "wait": b_wait, "off": lambda _: say("ComfyUI is off, the graphics card is free." if off() else "ComfyUI was not running.")}
        if a.command in BACKGROUND and not getattr(a, "what", None):
            p = running(a.command)
            if p and p.pid != os.getpid():
                say(f"{a.command} is already running. How far it is: studio status")
                return 0
            with noted(a.command):
                r = do[a.command](a)
        else:
            r = do[a.command](a)
        return r if isinstance(r, int) else 0
    except (StudioError, ConnectionError, ValueError, OSError) as e:
        say("ERROR:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
