"""Tests without a graphics card: python -m unittest discover -s tests

check and remove run through PowerShell like on a real PC, everything else with made-up files, pictures and servers.
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "studio"))
sys.dont_write_bytecode = True
WORK = tempfile.mkdtemp(prefix="studio_tests_")
os.environ["STUDIO_HOME"] = os.path.join(WORK, "home")
os.environ["HF_HOME"] = os.path.join(WORK, "hf")
import cli as C  # noqa: E402
import jobs as J  # noqa: E402

MODELS = json.load(open(os.path.join(ROOT, "studio", "models.json"), encoding="utf-8"))
SHELL = [os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass"] if os.name == "nt" else ["pwsh", "-NoProfile"]


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


def studio(*args, home=None, pc=None, models=None, script=None):
    """Runs studio.ps1 like a user does. pc: a made-up PC."""
    env = {**os.environ, "STUDIO_HOME": home or os.path.join(WORK, "empty")}
    os.makedirs(env["STUDIO_HOME"], exist_ok=True)
    if pc is not None:
        env["STUDIO_TEST_PC"] = os.path.join(WORK, "pc.json")
        with open(env["STUDIO_TEST_PC"], "w") as f:
            json.dump(pc, f)
    if models:
        env["STUDIO_MODELS"] = models
    r = subprocess.run([*SHELL, "-File", script or os.path.join(ROOT, "studio.ps1"), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL, timeout=300)
    return r.returncode, r.stdout, r.stderr


def pc(vram=12, memory=31.7, disk=300, system="Windows 11", battery=False, used=800, busy=0, name="NVIDIA GeForce RTX 4080 Laptop GPU"):
    card = {"name": name, "memory_mib": {12: 12282, 24: 24564, 8: 8188, 6: 6144}.get(vram, vram * 1024), "used_mib": used, "driver": "621.47", "busy_percent": busy} if vram else None
    return {"system": system, "memory_gb": memory, "disk_free_gb": disk, "on_battery": battery, "card": card}


def check(who=(), **k):
    code, out, err = studio("check", "--json", *who, pc=pc(**k))
    assert code == 0, out + err
    return {e["id"]: e for e in json.loads(out)["engines"]}


AUSTRIA = ("--country", "Austria", "--use", "client_work", "--revenue", "under_5m")


class Check(unittest.TestCase):
    def fits(self, **k):
        return {e["fits"] for e in check(**k).values()}

    def test_what_fits(self):
        r = check()
        measured = {k for k, e in MODELS["engines"].items() if e["measured"]}
        self.assertEqual({k for k, e in r.items() if e["fits"] == "measured"}, measured)
        self.assertEqual(self.fits(vram=24) - {"not tested"}, {"measured"})
        self.assertEqual(self.fits(vram=8), {"not tested"})
        self.assertEqual(self.fits(memory=15.8), {"not tested"})
        self.assertEqual(self.fits(system="Windows 10"), {"not tested"})
        for no in (dict(vram=6), dict(vram=0), dict(memory=7.9), dict(system="no Windows")):
            self.assertEqual(self.fits(**no), {"no"}, no)

    def test_full_disk(self):
        r = check(disk=15)
        for k, e in r.items():
            m = re.fullmatch(r"needs (\d+) GB more disk space", e["fits"])
            self.assertTrue(m, e["fits"])
            self.assertGreaterEqual(15 + int(m[1]), e["download_gb"] + 10)

    def test_what_the_page_says(self):
        def page(*who, **k):
            code, out, err = studio("check", *who, pc=pc(**k))
            self.assertEqual(code, 0, err)
            self.assertLessEqual(max(len(x) for x in out.splitlines() if "https://" not in x), 90, out)
            return re.sub(r"\s+", " ", out)
        t = page(*AUSTRIA)
        self.assertRegex(t, r"RTX 4080 Laptop, 12 GB \| 32 GB memory \| 300 GB disk space left( \|)? Windows 11")
        self.assertIn("Not legal advice. Licences read on 1 Jan 2027.", t)
        for x in ("below 5 million", "below 10 million", "https://github.com/Lightricks/LTX-2/blob/", "https://huggingface.co/black-forest-labs/"):
            self.assertIn(x, t)
        for x in ("battery", "disk space left. The studio", "is busy"):
            self.assertNotIn(x, t)
        self.assertIn("tell me country", page())
        self.assertIn("battery", page(battery=True))
        self.assertIn("low-disk mode", page(disk=30))
        self.assertIn("is busy", page(used=9000))
        self.assertIn("need an NVIDIA card", page(vram=0))
        self.assertIn("at least 8 GB", page(vram=6))
        self.assertIn("Nobody has tested", page(vram=8))
        self.assertIn("I don't know the country", page("--country", "Atlantis"))

    def test_licences(self):
        def verdicts(country, use, revenue=None):
            r = check(("--country", country, "--use", use, *(("--revenue", revenue) if revenue else ())))
            for k, e in r.items():
                if MODELS["licences"][MODELS["engines"][k]["licence"]]["conditions"]:
                    self.assertNotEqual(e["licence"], "yes", (country, use, revenue, k))
                    self.assertTrue(e["conditions"], "the conditions have to stay visible")
            self.assertEqual({r[k]["licence"] for k in ("zimage", "wan", "pan2")}, {"yes"})
            return r["ltx"]["licence"], r["flux"]["licence"]
        for country in ("Austria", "AT", "Germany", "Deutschland", "USA", "us", "United States"):
            self.assertEqual(verdicts(country, "client_work", "under_5m"), ("with conditions",) * 2, country)
        self.assertEqual(verdicts("Austria", "private"), ("with conditions",) * 2)
        self.assertEqual(verdicts("Germany", "private", "more"), ("with conditions",) * 2)
        self.assertEqual(verdicts("Germany", "own_business", "under_10m"), ("with conditions", "paid licence needed"))
        self.assertEqual(verdicts("US", "client_work", "more"), ("paid licence needed",) * 2)
        self.assertEqual(verdicts("Iran", "client_work", "under_5m"), ("unclear",) * 2)

    def test_missing_answers(self):
        for who in ((), ("--country", "Austria"), ("--country", "Austria", "--use", "client_work"), ("--use", "private"), ("--country", "Atlantis", "--use", "private")):
            self.assertEqual({e["licence"] for e in check(who).values()}, {"tell me country, use and revenue"}, who)

    def test_wrong_words(self):
        for wrong in (("--use", "fun"), ("--revenue", "lots"), ("--colour", "red"), ("--country",)):
            code, out, _ = studio("check", *wrong, pc=pc())
            self.assertEqual(code, 1, wrong)
            self.assertTrue(out.strip())


class Setup(unittest.TestCase):
    def test_nothing_happens_without_yes(self):
        home = os.path.join(WORK, "no_yes")
        for args in ((), ("--engines", "zimage,wan")):
            code, out, err = studio("setup", *args, home=home, pc=pc())
            self.assertEqual(code, 0, err)
            self.assertIn("Nothing was changed", out)
            self.assertEqual(os.listdir(home), [])
        self.assertIn("12.2 GB", out)

    def test_refuses(self):
        home = os.path.join(WORK, "refuses")
        rich = ("--country", "AT", "--use", "client_work", "--revenue", "more")
        for args, k, word in ((("--engines", "flux", *rich), {}, "paid licence needed"), (("--engines", "zimage"), dict(vram=6), "would not run"),
                              (("--engines", "ltx"), dict(disk=20), "more disk space"), (("--engines", "magic"), {}, "no engine called")):
            code, out, _ = studio("setup", *args, "--yes", home=home, pc=pc(**k))
            self.assertEqual(code, 1, args)
            self.assertIn(word, out)
            self.assertEqual(os.listdir(home), [])

    def test_space_for_what_is_still_missing(self):
        home = os.path.join(WORK, "half_done")
        files, checked = MODELS["engines"]["ltx"]["files"], {}
        for k in files[:-1]:                                          # everything but one file is here already
            d = MODELS["files"][k]
            place = os.path.join(home, "data", "models", d["folder"], d["name"])
            os.makedirs(os.path.dirname(place), exist_ok=True)
            open(place, "w").close()
            checked[k] = [0, 0]
        os.makedirs(os.path.join(home, "comfyui"))
        with open(os.path.join(home, "data", "checked.json"), "w") as f:
            json.dump(checked, f)
        rest = MODELS["files"][files[-1]]["bytes"] / 1e9
        for disk, word in ((rest + 21, "--yes starts it"), (rest + 15, "more disk space")):
            _, out, err = studio("setup", "--engines", "ltx", home=home, pc=pc(disk=disk))
            self.assertIn(word, out.replace("\n", " "), err)
        os.makedirs(os.path.join(home, "data", "download"))
        with open(os.path.join(home, "data", "download", files[-1] + ".part"), "wb") as f:
            f.truncate(200_000_000)                                   # an interrupted download counts too
        self.assertIn("--yes starts it", studio("setup", "--engines", "ltx", home=home, pc=pc(disk=rest + 19.9))[1].replace("\n", " "))

    def test_space_for_all_engines_together(self):
        home = os.path.join(WORK, "together")
        code, out, _ = studio("setup", "--engines", "ltx,wan,pan2", "--yes", home=home, pc=pc(disk=90))
        self.assertEqual(code, 1, out)
        self.assertIn("Together these engines need", out)
        self.assertEqual(os.listdir(home), [])
        self.assertIn("--yes starts it", studio("setup", "--engines", "ltx,wan,pan2", home=home, pc=pc(disk=160))[1].replace("\n", " "))

    def test_help_and_unknown_words_change_nothing(self):
        home = os.path.join(WORK, "words")
        os.makedirs(os.path.join(home, "logs"))
        for args, word in ((("remove", "--yes", "--help"), "deletes only with --yes"), (("remove", "everything", "--yes"), "Nothing was deleted"), (("setup", "--engines", "zimage", "flux", "--yes"), "with commas"),
                           (("check", "--country", "United", "Kingdom"), "quotes")):
            self.assertIn(word, studio(*args, home=home, pc=pc())[1].replace("\n", " "), args)
        self.assertEqual(os.listdir(home), ["logs"])

    def test_conditions_come_first(self):
        _, out, _ = studio("setup", "--engines", "ltx", home=os.path.join(WORK, "first"), pc=pc())
        self.assertIn("10 million", out)
        self.assertIn("LICENSE-2_x", out)


class Server(BaseHTTPRequestHandler):
    """A tiny download server that can break off, like a weak line."""
    content, breaks, asked, status = b"", 0, [], None

    def do_GET(self):
        c = type(self)
        c.asked.append((self.path, self.headers.get("Range"), self.headers.get("Authorization")))
        if c.status:
            self.send_response(c.status)
            self.end_headers()
            return
        begin = int(re.match(r"bytes=(\d+)-", self.headers["Range"])[1]) if self.headers.get("Range") else 0
        body = c.content[begin:]
        self.send_response(206 if begin else 200)
        self.send_header("Content-Length", str(len(body)))
        if begin:
            self.send_header("Content-Range", f"bytes {begin}-{len(c.content) - 1}/{len(c.content)}")
        self.end_headers()
        if c.breaks:
            c.breaks -= 1
            self.wfile.write(body[:len(c.content) // 3])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(body)

    do_HEAD = do_GET

    def log_message(self, *_):
        pass


class Download(unittest.TestCase):
    """Two small made-up model files instead of the real ones."""

    def setUp(self):
        self.content = os.urandom(3_000_000)
        Server.content, Server.breaks, Server.asked, Server.status = self.content, 0, [], None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        file = dict(repo="org/model", revision="abc", path="x/file.safetensors", folder="vae", name="file.safetensors", bytes=len(self.content),
                    sha256=hashlib.sha256(self.content).hexdigest(), licence="apache-2.0", gated=False)
        self.before = C.FILES, C.ENGINES, C.HF, C.free_gb
        C.FILES, C.ENGINES, C.HF = {"a": file}, {"tiny": dict(name="Tiny", kind="pictures", files=["a"])}, self.url
        C.free_gb = lambda path=None: 100.0
        self.file = file
        shutil.rmtree(C.DATA, ignore_errors=True)
        self.part = os.path.join(C.DATA, "download", "a.part")

    def tearDown(self):
        C.FILES, C.ENGINES, C.HF, C.free_gb = self.before
        self.server.shutdown()
        self.server.server_close()

    def setup_tiny(self, *more):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = C.main(["setup", "--engines", "tiny", "--no-comfyui", *more])
        return code, out.getvalue()

    def test_goes_on_after_a_break(self):
        Server.breaks = 2
        with contextlib.redirect_stdout(io.StringIO()):
            part = C.fetch("a", pause=0)
        with open(part, "rb") as f:
            self.assertEqual(f.read(), self.content)
        self.assertEqual([r for _, r, _ in Server.asked], [None, "bytes=1000000-", "bytes=2000000-"])

    def test_goes_on_after_a_restart(self):
        os.makedirs(os.path.dirname(self.part))
        with open(self.part, "wb") as f:
            f.write(self.content[:1_234_567])
        with contextlib.redirect_stdout(io.StringIO()):
            C.accept("a", C.fetch("a"))
        self.assertEqual(Server.asked[0][1], "bytes=1234567-")
        self.assertTrue(C.ready("tiny"))

    def test_wrong_checksum_is_never_used(self):
        self.file["sha256"] = "0" * 64
        code, out = self.setup_tiny()
        self.assertEqual(code, 1)
        self.assertIn("checksum is wrong", out)
        self.assertFalse(os.path.exists(self.part) or os.path.exists(C.place_of(self.file)))

    def test_full_disk(self):
        C.free_gb = lambda path=None: 5.0
        code, out = self.setup_tiny()
        self.assertEqual(code, 1)
        self.assertIn("Not enough disk space", out)
        self.assertEqual(Server.asked, [])

    def test_gives_up_kindly(self):
        Server.status = 503
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(C.StudioError, "continues at the same place"):
            C.fetch("a", patience=3, pause=0)
        self.assertEqual(len(Server.asked), 3)

    def test_terms_not_accepted(self):
        self.file["gated"] = True
        for status, word in ((401, "sign-in"), (403, "not accepted yet")):
            Server.status = status
            with self.assertRaisesRegex(C.StudioError, word):
                C.fetch("a")

    def test_links_files_you_have(self):
        own = os.path.join(WORK, "own")
        os.makedirs(own, exist_ok=True)
        same_length = os.path.join(own, "a_wrong.safetensors")
        right = os.path.join(own, "renamed.safetensors")
        with open(same_length, "wb") as f:
            f.write(b"x" * len(self.content))
        with open(right, "wb") as f:
            f.write(self.content)
        before = os.stat(right)
        with contextlib.redirect_stdout(io.StringIO()):
            C.main(["setup", "--engines", "tiny", "--no-comfyui", "--models-from", own])
        self.assertTrue(os.path.samefile(right, C.place_of(self.file)))
        self.assertEqual(Server.asked, [])
        self.assertTrue(os.path.exists(same_length))
        self.assertEqual((before.st_size, before.st_mtime), (os.stat(right).st_size, os.stat(right).st_mtime))
        os.remove(C.place_of(self.file))
        self.assertTrue(os.path.exists(right))


class Hub(BaseHTTPRequestHandler):
    """A tiny Hugging Face: knows one good sign-in, hands it out in the browser way, and one model with terms."""
    asked, answer = [], {"access_token": "hf_new", "refresh_token": "r", "expires_in": 999999}

    def give(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).asked.append(self.path)
        if self.path == "/oauth/device":
            return self.give(200, dict(device_code="d", user_code="SECRET-CODE", verification_uri="http://x/device", verification_uri_complete="http://x/device?code=SECRET-CODE", interval=0, expires_in=30))
        self.give(400 if "error" in type(self).answer else 200, type(self).answer)

    def do_GET(self):
        type(self).asked.append(self.path)
        who = (self.headers.get("Authorization") or "")[7:]
        if who not in ("hf_new", "hf_other"):
            return self.give(401, {"error": "Invalid credentials"})
        if "whoami" in self.path:
            return self.give(200, {"name": "somebody", "type": "user", "auth": {"type": "oauth"}})
        self.give(200 if who == "hf_other" else 403, {})

    do_HEAD = do_GET

    def log_message(self, *_):
        pass


class SignIn(unittest.TestCase):
    def setUp(self):
        Hub.asked, Hub.answer = [], {"access_token": "hf_new", "refresh_token": "r", "expires_in": 999999}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.home = tempfile.mkdtemp(dir=WORK)
        self.other = os.path.join(self.home, "other", "token")
        os.makedirs(os.path.dirname(self.other))
        self.own = os.path.join(self.home, "data", "huggingface", "token")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def run_it(self, what, url=None):
        """In a process of its own, with a browser that only says it was opened. stdin is the null device like in the background."""
        env = {k: v for k, v in os.environ.items() if k not in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "STUDIO_OTHER_SIGN_IN", "HF_HOME")}
        env |= {"STUDIO_HOME": self.home, "HF_TOKEN_PATH": self.other, "HF_ENDPOINT": url or f"http://127.0.0.1:{self.server.server_port}", "PYTHONUTF8": "1", "NO_PROXY": "127.0.0.1"}
        code = (f"import sys, webbrowser; sys.path.insert(0, {os.path.join(ROOT, 'studio')!r}); webbrowser.open = lambda u: print('BROWSER', file=sys.stderr) or True; import cli; sys.exit(cli.main(['setup', {what!r}]))")
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertNotIn("Traceback", r.stderr)
        for secret in ("SECRET-CODE", "hf_new", "hf_other", "hf_old"):
            self.assertNotIn(secret, r.stdout + r.stderr)
        return r.returncode, r.stdout, r.stderr

    def test_first_time(self):
        code, out, err = self.run_it("sign-in")
        self.assertEqual(code, 0, out + err)
        self.assertIn("BROWSER", err)
        self.assertIn("Signed in as somebody", out)
        self.assertTrue(os.path.exists(self.own))
        self.assertFalse(os.path.exists(self.other))

    def test_old_sign_in_is_replaced_here_and_untouched_there(self):
        with open(self.other, "w") as f:
            f.write("hf_old")
        code, out, err = self.run_it("sign-in")
        self.assertEqual(code, 0, out + err)
        self.assertIn("no longer valid", out)
        with open(self.other) as f:
            self.assertEqual(f.read(), "hf_old")
        self.assertEqual(os.listdir(os.path.dirname(self.other)), ["token"])
        self.assertIn("Already signed in", self.run_it("sign-in")[1])

    def test_refused(self):
        Hub.answer = {"error": "access_denied"}
        code, out, _ = self.run_it("sign-in")
        self.assertEqual(code, 1)
        self.assertIn("was refused", out)

    def test_access_says_what_is_missing(self):
        self.assertIn("not signed in", self.run_it("access")[1])
        for sign, word in (("hf_old", "the sign-in has ended"), ("hf_new", "accept them yourself"), ("hf_other", ": accepted")):
            with open(self.other, "w") as f:
                f.write(sign)
            self.assertIn(word, self.run_it("access")[1])
        self.assertIn("can't be reached", self.run_it("access", "http://127.0.0.1:9")[1])


class Program(unittest.TestCase):
    """Download, checksum and unpacking of ComfyUI, with a tiny made-up package."""

    def test_own_way(self):
        import tarfile
        pack = io.BytesIO()
        with tarfile.open(fileobj=pack, mode="w") as t:
            i = tarfile.TarInfo("Top/ComfyUI/main.py")
            i.size = 5
            t.addfile(i, io.BytesIO(b"hello"))
        Server.content, Server.breaks, Server.asked, Server.status = pack.getvalue(), 0, [], None
        server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        home, models = os.path.join(WORK, "program"), os.path.join(WORK, "models.json")
        right = hashlib.sha256(Server.content).hexdigest()
        try:
            for checksum, breaks in (("0" * 64, 0), (right, 1)):
                Server.breaks = breaks
                with open(models, "w") as f:
                    json.dump({**MODELS, "program": dict(name="x", version="0.0", url=f"http://127.0.0.1:{server.server_port}/c.7z", bytes=len(Server.content), sha256=checksum,
                                                         top_folder="Top", unpacked_bytes_about=1000)}, f)
                code, out, err = studio("setup", "--engines", "none", "--only-program", "--yes", home=home, pc=pc(), models=models)
                there = os.path.exists(os.path.join(home, "comfyui", "ComfyUI", "main.py"))
                if checksum == right:
                    self.assertEqual(code, 0, out + err)
                    self.assertTrue(there)
                    self.assertIn("bytes=", str(Server.asked[-1][1]))
                else:
                    self.assertEqual(code, 1, out + err)
                    self.assertIn("checksum is wrong", out, err)
                    self.assertFalse(there or os.path.exists(os.path.join(home, "data", "download", "comfyui.part")))
        finally:
            server.shutdown()
            server.server_close()


    def test_only_one_setup_at_a_time(self):
        home = os.path.join(WORK, "busy")
        os.makedirs(os.path.join(home, "data"))
        with open(os.path.join(home, "data", "setup.lock"), "w") as f:
            if os.name != "nt":
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX)
            for args, word in ((("setup", "--engines", "none", "--only-program", "--yes"), "Another setup"), (("remove", "--yes"), "Nothing was deleted")):
                code, out, err = studio(*args, home=home, pc=pc())
                self.assertEqual(code, 1, out + err)
                self.assertIn(word, out)
        self.assertEqual(studio("remove", "--yes", home=home)[0], 0)
        self.assertEqual(os.listdir(home), [])


class Start(unittest.TestCase):
    def test_goes_on_without_a_switch_this_pc_does_not_know(self):
        import cli as C
        from unittest import mock
        home = os.path.join(WORK, "start")
        os.makedirs(home)
        with open(os.path.join(home, "main.py"), "w") as f:
            f.write("")
        lines = []

        def started(line, folder, log):
            lines.append(line)
            log.write(b"" if len(lines) > 1 else b"Comfy Kitchen attention is unavailable. Install another build\n")
            return mock.Mock(pid=1, poll=lambda: None if len(lines) > 1 else 1)
        with mock.patch.multiple(C, comfyui=lambda: home, detached=started, off=lambda: True, free_gb=lambda: 100.0, LOGS=os.path.join(home, "logs"),
                                 DATA=os.path.join(home, "data"), alive=lambda: len(lines) > 1, say=lambda *a: None):
            self.assertTrue(C.start(["--use-ck-attention", "--fast-disk"]))
        self.assertIn("--use-ck-attention", lines[0])
        self.assertNotIn("--use-ck-attention", lines[1])
        self.assertIn("--fast-disk", lines[1])


class Processes(unittest.TestCase):
    def test_a_number_of_somebody_else(self):
        """After a restart the number in the file belongs to another program, maybe one nobody may look at."""
        from unittest import mock
        import psutil
        for name in ("setup.pid.json", os.path.join("..", "data", "server.json")):
            C.write(os.path.join(C.LOGS, name), {"pid": os.getpid()})
        for broken in (None, psutil.AccessDenied(), psutil.NoSuchProcess(1)):
            with mock.patch.object(psutil.Process, "cmdline", side_effect=broken, return_value=["other"]), contextlib.redirect_stdout(io.StringIO()):
                self.assertIsNone(C.running("setup"))
                self.assertEqual(C.main(["setup", "--stop"]), 0)
                self.assertEqual(C.main(["status"]), 0)
                C.write(os.path.join(C.DATA, "server.json"), {"pid": os.getpid()})
                self.assertEqual(C.main(["off"]), 0)
        self.assertFalse(os.path.exists(os.path.join(C.DATA, "server.json")))

    def test_goes_on_when_nobody_reads(self):
        code = f"import sys; sys.path.insert(0, {os.path.join(ROOT, 'studio')!r}); import cli; [cli.say('x' * 9999) for _ in range(50)]; print('DONE', file=sys.stderr)"
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        p.stdout.close()
        self.assertEqual(p.stderr.read().strip(), "DONE")
        p.stderr.close()
        self.assertEqual(p.wait(60), 0)

    def test_long_commands_never_run_twice(self):
        from unittest import mock
        seen = []
        with mock.patch.object(C, "b_measure", lambda a: seen.append(C.read(os.path.join(C.LOGS, "measure.pid.json"))["pid"])):
            self.assertEqual(C.main(["measure"]), 0)
            self.assertEqual(seen, [os.getpid()])
            self.assertFalse(os.path.exists(os.path.join(C.LOGS, "measure.pid.json")))
            out = io.StringIO()
            with mock.patch.object(C, "running", lambda c: mock.Mock(pid=1)), contextlib.redirect_stdout(out):
                self.assertEqual(C.main(["measure"]), 0)
            self.assertIn("already running", out.getvalue())
            self.assertEqual(len(seen), 1)

    def test_self_test_leaves_comfyui_on_for_others(self):
        from unittest import mock
        import self_test
        for before, queue, ended in ((None, {}, 1), ({"system": {}}, {}, 0), (None, {"queue_running": [1]}, 0)):
            calls = []
            on = iter([before] + [{"system": {"comfyui_version": "x"}}] * 9)
            with mock.patch.multiple(C, alive=lambda: next(on), start=lambda: True, off=lambda: calls.append(1), ask=lambda path, **k: queue if "queue" in path else {}), mock.patch.object(self_test.J, "one_of_each", dict):
                self_test.comfyui()
            self.assertEqual(len(calls), ended)


@unittest.skipUnless(os.name == "nt", "studio.cmd only runs on Windows")
class Entry(unittest.TestCase):
    def test_folder_with_umlaut_and_text_with_quotes(self):
        home = os.path.join(WORK, "J\u00f6rg & co")
        shutil.copytree(os.path.join(ROOT, "studio"), os.path.join(home, "studio"), ignore=shutil.ignore_patterns("__pycache__"))
        for f in ("studio.cmd", "studio.ps1"):
            shutil.copy(os.path.join(ROOT, f), home)
        other = os.path.join(WORK, "k\u00fcche")
        os.makedirs(other)
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(other, "python_embeded"), os.path.dirname(sys.executable)], check=True, capture_output=True)
        with open(os.path.join(home, "profile.json"), "w", encoding="utf-8") as f:
            json.dump({"comfyui": other}, f, ensure_ascii=False)
        os.makedirs(os.path.join(home, "data"))
        with open(os.path.join(home, "data", "python.path"), "wb") as f:
            f.write(os.path.join(other, "python_embeded", "python.exe").encode("cp850"))
        with open(os.path.join(home, "run.cmd"), "w", encoding="ascii") as f:
            f.write('@chcp %1 >nul\n@call "%~dp0studio.cmd" status\n@call "%~dp0studio.cmd" pick "no \\"such\\" list.json" a=1\n')
        env = {k: v for k, v in os.environ.items() if k != "STUDIO_HOME"}
        try:
            for page in ("850", "65001"):
                r = subprocess.run(["cmd", "/c", r".\run.cmd", page], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL, creationflags=0x08000000, cwd=home, timeout=120)
                self.assertIn("no engine yet", r.stdout, page + r.stderr)
                self.assertIn('no "such" list.json', r.stdout, page + r.stderr)
        finally:
            os.rmdir(os.path.join(other, "python_embeded"))


class Measure(unittest.TestCase):
    def test_only_a_clear_gain_changes_the_setting(self):
        import cli as C
        self.assertEqual(C.fastest({"standard": 66.0, "disk": 32.0, "everything": 62.0}), "disk")
        self.assertEqual(C.fastest({"standard": 72.3, "disk": 65.2}), "standard")
        self.assertEqual(C.fastest({"disk": 65.2, "everything": 60.0}), "everything")


class Jobs(unittest.TestCase):
    def test_every_job_and_every_file(self):
        names = {k: {f["name"] for f in (MODELS["files"][x] for x in e["files"])} | {MODELS["files"][x].get("copy_with_fixed_names") for x in e["files"]} for k, e in MODELS["engines"].items()}
        used = {k: set() for k in names}
        for name, (engine, job) in J.one_of_each().items():
            for n in job.values():
                for v in n["inputs"].values():
                    if isinstance(v, str) and v.endswith(".safetensors"):
                        self.assertIn(v, names[engine], name)
                        used[engine].add(v)
                    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                        self.assertIn(v[0], job, name)
        for k, e in MODELS["engines"].items():
            for x in e["files"]:
                f = MODELS["files"][x]
                self.assertTrue({f["name"], f.get("copy_with_fixed_names")} & used[k], f"{x} is downloaded but never used")

    def test_every_format(self):
        for f in J.FORMATS:
            J.picture_zimage("t", 1, f), J.picture_flux("t", 1, f), J.wan("t", 1, "a.png", f), J.pan2({x: "x" for x in J.PAN_FIELDS}, 1, f)
            for s in "SML":
                j = J.ltx("t", 1, f, s, 5)
                self.assertEqual((j["8"]["inputs"]["width"] % 32, j["8"]["inputs"]["length"] % 8), (0, 1))

    def test_kind_errors(self):
        for wrong in (lambda: J.ltx("t", 1, loop=True), lambda: J.wan("t", 1, None), lambda: J.pan2("plain text", 1), lambda: J.pan2({"a": 1}, 1), lambda: J.picture_zimage("t", 1, references=["a"])):
            self.assertRaises(ValueError, wrong)

    def test_models_json_is_complete(self):
        for k, f in MODELS["files"].items():
            self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$", k)
            self.assertRegex(f["revision"], r"^[0-9a-f]{40}$", k)
            self.assertRegex(f["licence_source"], r"^https://\S+/blob/[0-9a-f]{40}/\S+$", k)
            self.assertIn(f["licence"], MODELS["licences"])
        page = open(os.path.join(ROOT, "docs", "licences.md"), encoding="utf-8").read()
        for link in {f["licence_source"] for f in MODELS["files"].values()} | {MODELS["program"]["licence_source"]}:
            self.assertIn(link, page)

    def test_examples(self):
        import self_test
        self.assertIn("scenes", self_test.scene_lists())


class Commands(unittest.TestCase):
    """The commands from picture to night, with a made-up ComfyUI that answers every job at once."""

    def setUp(self):
        from unittest import mock
        import self_test
        from PIL import Image
        self.jobs, self.fail = [], set()
        shutil.rmtree(C.PROJECTS, ignore_errors=True)

        def calculate(job, timeout=0):
            kinds = {n["class_type"] for n in job.values()}
            self.jobs.append(kinds)
            if len(self.jobs) in self.fail:
                raise C.StudioError("KSampler: torch.OutOfMemoryError: Allocation on device")
            os.makedirs(os.path.join(C.DATA, "output"), exist_ok=True)
            z = os.path.join(C.DATA, "output", f"r{len(self.jobs)}" + (".png" if "SaveImage" in kinds else ".mov"))
            if z.endswith(".png"):
                Image.new("RGB", (90, 160), (40, 90, 160)).save(z)
            else:
                self_test.master(z, 0.5, (144, 256), with_sound=False)
            return [z], dict(seconds=1.0, vram_max_gb=1.0, ram_min_free_gb=1.0, disk_min_free_gb=99.0, parts={})
        for name, new in dict(calculate=calculate, ready=lambda e: e != "pan2", wait_for_card=lambda *a, **k: None, free_gb=lambda path=None: 100.0, card_load=lambda: None,
                              on_battery=lambda: False, off=lambda: False, nvidia=lambda fields: None, alive=lambda: None).items():
            m = mock.patch.object(C, name, new)
            m.start()
            self.addCleanup(m.stop)
        m = mock.patch.object(C.time, "sleep", lambda s: None)
        m.start()
        self.addCleanup(m.stop)

    def run_studio(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = C.main(list(args))
        return code, out.getvalue()

    def files(self, project, kind):
        d = os.path.join(C.PROJECTS, project, kind)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def test_picture_sample_shoot(self):
        code, out = self.run_studio("picture", "--project", "p", "--name", "cup", "--text", "a cup", "--count", "3")
        self.assertEqual(code, 0, out)
        pictures = self.files("p", "pictures")
        self.assertEqual(len(pictures), 3)
        first = os.path.join(C.PROJECTS, "p", "pictures", pictures[0])
        with open(first, "rb") as f:
            self.assertIn(b"trainedAlgorithmicMedia", f.read())
        self.fail = {len(self.jobs) + 1}                              # not enough memory: once more, one size smaller
        for command in ("sample", "shoot"):
            code, out = self.run_studio(command, "--project", "p", "--name", "cup", "--image", first, "--text", "steam", "--seed", "5")
            self.assertEqual(code, 0, out)
        self.assertEqual((self.files("p", "samples"), self.files("p", "masters"), self.files("p", "finished")), (["cup_ltx_5.mov"], ["cup_ltx_5.mov"], ["cup_ltx_5_cinema.mp4"]))
        self.assertEqual(self.run_studio("shoot", "--project", "p", "--name", "cup", "--image", first, "--text", "steam", "--seed", "5")[0], 0)
        self.assertIn("cup_ltx_5_v2.mov", self.files("p", "masters"), "an older result is never overwritten")
        code, out = self.run_studio("compare", "--project", "p", "--name", "cup", "--image", first, "--text", "steam")
        self.assertEqual(code, 0, out)
        self.assertIn("Side by side", out)

    def test_night_goes_on(self):
        plan = os.path.join(WORK, "list.json")
        with open(plan, "w") as f:
            json.dump({"project": "n", "scenes": [dict(name="a", image_text="x", images=2, text="t", variants=1), dict(name="b", image_text="y", images=1, text="t", variants=1, engines=["ltx", "wan"])]}, f)
        code, out = self.run_studio("night", plan, "--only", "pictures")
        self.assertEqual((code, len(self.files("n", "pictures")), len(self.files("n", "finished"))), (0, 3, 0), out)
        self.assertEqual(self.run_studio("pick", plan, "a=1")[0], 0)
        self.assertEqual(self.run_studio("pick", plan, "a=7")[0], 1)
        self.fail = {len(self.jobs) + 1, len(self.jobs) + 2, len(self.jobs) + 3, len(self.jobs) + 4}    # the first clip fails completely, the night goes on
        code, out = self.run_studio("night", plan)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.files("n", "finished")), 2, out)
        code, out = self.run_studio("night", plan)                    # the same command only makes what is missing
        self.assertEqual(self.files("n", "finished"), ["a_1_ltx_1000_cinema.mp4", "b_0_ltx_1000_cinema.mp4", "b_0_wan_1000_cinema.mp4"], out)
        done = len(self.jobs)
        self.run_studio("night", plan)
        self.assertEqual(len(self.jobs), done)
        self.assertTrue(os.path.exists(os.path.join(C.PROJECTS, "n", "overview.html")))

    def test_night_in_the_background_can_be_stopped(self):
        from unittest import mock
        import psutil
        with mock.patch.object(C, "__file__", os.path.join(WORK, "sleeper.py")):
            with open(C.__file__, "w") as f:
                f.write("import time\ntime.sleep(60)\n")
            self.assertEqual(self.run_studio("night", "list.json", "--background")[0], 0)
            p = C.running("night")
            self.assertTrue(p)
            self.assertIn("already running", self.run_studio("night", "list.json", "--background")[1])
            self.assertEqual(self.run_studio("night", "--stop")[0], 0)
            self.assertIsNone(C.running("night"))
            self.assertFalse(p.is_running() and p.status() != psutil.STATUS_ZOMBIE)

    def test_kind_errors(self):
        for args, word in ((("night",), "Which list"), (("film", "nothing.json"), "not found"), (("shoot", "--engine", "pan2", "--text", "x"), "not installed"), (("compare", "--engines", "ltx", "--text", "x"), "two engines")):
            code, out = self.run_studio(*args)
            self.assertEqual(code, 1, args)
            self.assertIn(word, out)


class Film(unittest.TestCase):
    def test_film_and_labels(self):
        import look as L
        import self_test
        from PIL import Image
        d = os.path.join(WORK, "film")
        os.makedirs(d)
        m = self_test.master(os.path.join(d, "m.mov"), 1.0, (272, 480))
        r = L.film({"target": "film.mp4", "format": "square", "look": "night", "scenes": [{"file": "m.mov"}, {"file": "m.mov", "blend": 0.25}, {"file": "m.mov", "to": 0.5}],
                    "texts": [{"text": "A test", "from": 0.1, "to": 1}]}, d)
        f = L.facts(r["file"])
        self.assertEqual((f["width"], f["height"], f["rate"], f["frames"], f["sound"]), (1080, 1080, 24.0, 54, True))
        self.assertAlmostEqual(r["seconds"], 2.25)
        with open(r["file"], "rb") as b:
            b = b.read()
        for x in (b"trainedAlgorithmicMedia", b"in-house-studio"):
            self.assertEqual(b.count(x), 1)
        for x in (b"class_type", b"A test"):
            self.assertNotIn(x, b)
        size = os.path.getsize(r["file"])
        L.label_ai(r["file"])                                         # a second label changes nothing
        self.assertEqual(os.path.getsize(r["file"]), size)
        p = os.path.join(d, "p.png")
        Image.new("RGB", (64, 48), (200, 30, 30)).save(p)
        L.label_ai(L.label_ai(p))
        self.assertEqual(Image.open(p).getpixel((5, 5)), (200, 30, 30))
        for file in (r["file"], p, m):
            if file == m:
                L.label_ai(m)
                self.assertEqual(L.facts(m)["frames"], 24)
            x = json.loads(subprocess.run(["node", os.path.join(ROOT, "tools", "cli.mjs"), "file", file, "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
            self.assertTrue(x["ai_label"], file)
            self.assertEqual(x["gives_away"], [], file)
        L.sheet([r["file"], p], os.path.join(d, "sheet.jpg"))
        L.clip(m, os.path.join(d, "one.mp4"), "neutral", "square", grain=0)
        self.assertEqual(L.measure(os.path.join(d, "one.mp4"))["warnings"], [])


    def test_no_marks_at_the_edge(self):
        """With several threads the colour conversion wrote short light lines into the left edge, in files that are 1080 wide."""
        import look as L
        import numpy as np
        file = os.path.join(WORK, "edge.mp4")
        picture = np.stack([np.tile(np.linspace(0.1, 0.5, 1080, dtype=np.float32), (1920, 1)) * f for f in (1, 0.8, 0.6)], 2)
        w = L.Writer(file, (1080, 1920), with_sound=False)
        for _ in range(3):
            w.frame((picture * 255).round().astype(np.uint8))
        w.finish(None)
        for f in L.frames(file):
            left = f[:, :16].mean((1, 2))
            self.assertLess(float(np.abs(left - np.median(left)).max()), 0.01)


class Remove(unittest.TestCase):
    def test_only_the_own_folder(self):
        around = os.path.join(WORK, "around")
        home = os.path.join(around, "studio folder")
        outside = os.path.join(around, "models")
        keep = [os.path.join(around, "bait.txt"), os.path.join(around, "studio folder 2.txt"), os.path.join(outside, "big.safetensors"), os.path.join(home, "README.md"),
                os.path.join(home, "projects", "p", "clip.mp4")]
        gone = [os.path.join(home, "comfyui", "x", "a.py"), os.path.join(home, "data", "models", "other.safetensors"), os.path.join(home, "logs", "l.txt"), os.path.join(home, "profile.json")]
        for p in keep + gone:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write("{}")
        os.chmod(gone[0], 0o444)
        link = os.path.join(home, "data", "models", "linked.safetensors")
        os.link(keep[2], link)
        folder_link = os.path.join(home, "data", "elsewhere")
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", folder_link, outside], check=True, capture_output=True)
        else:
            os.symlink(outside, folder_link)
        for p in (keep[0], keep[2]):                                  # a read-only original stays read-only, also behind a link
            os.chmod(p, 0o444)
        os.link(keep[0], os.path.join(outside, "bait.txt"))
        code, out, err = studio("remove", home=home)
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing was deleted", out)
        for p in keep + gone + [link]:
            self.assertTrue(os.path.exists(p), p)
        code, out, err = studio("remove", "--yes", home=home)
        self.assertEqual(code, 0, out + err)
        for p in keep:
            self.assertTrue(os.path.exists(p), p)
        for p in gone + [link, folder_link]:
            self.assertFalse(os.path.lexists(p), p)
        for p in (keep[0], keep[2], os.path.join(outside, "bait.txt")):
            self.assertFalse(os.access(p, os.W_OK) and os.name == "nt", p)
        code, out, _ = studio("remove", "--yes", "--with-projects", home=home)
        self.assertFalse(os.path.exists(os.path.join(home, "projects")))
        self.assertTrue(os.path.exists(keep[0]) and os.path.exists(keep[2]))


class Repository(unittest.TestCase):
    """What must not be in here."""

    def test_files_in_examples_have_quotes(self):
        for f in ("README.md", "CLAUDE.md", os.path.join(".claude", "skills", "studio", "SKILL.md"), os.path.join("docs", "directing.md")):
            with open(os.path.join(ROOT, f), encoding="utf-8") as z:
                self.assertNotRegex(z.read(), r"--text\S* @", f)      # PowerShell reads a bare @name as something else

    def texts(self):
        skip = {".git", "comfyui", "data", "projects", "logs", "node_modules", "__pycache__", "media", "font"}
        for root, folders, names in os.walk(ROOT):
            folders[:] = [x for x in folders if x not in skip]
            for n in names:
                if n not in ("profile.json",) and not n.endswith((".pyc", ".clean.png")):
                    p = os.path.join(root, n)
                    with open(p, encoding="utf-8") as f:
                        yield os.path.relpath(p, ROOT).replace("\\", "/"), f.read()

    def test_english_only(self):
        german = re.compile(r"[\u00e4\u00f6\u00fc\u00df\u00c4\u00d6\u00dc]|\b(?:und|nicht|oder|eine[rnms]?|wird|werden|für|bild|bilder|datei|dateien|fehler|ordner|laden|fertig|zeit|szene|szenen|startbild|korn|hoch|quer|nacht|probe|dreh|pruefen|schritt)\b", re.I)
        wanted = {"tools/check-licence.mjs", "tests/checks.test.mjs", "tests/test_studio.py"}   # they know "Österreich" as an answer
        for name, t in self.texts():
            if name not in wanted:
                self.assertIsNone(german.search(t), f"{name}: {german.search(t)}")

    def test_no_paths_from_a_pc(self):
        for name, t in self.texts():
            if name.startswith("tests/"):
                continue
            for m in re.findall(r"\b[A-Za-z]:[\\/]+[\w.-]*", t):
                self.assertIn(m.replace("\\\\", "\\"), ("C:\\in-house-studio",), f"{name}: {m}")

    def test_script_is_ascii(self):
        with open(os.path.join(ROOT, "studio.ps1"), "rb") as f:
            self.assertTrue(f.read().isascii())

    def test_links_to_files(self):
        for name, t in self.texts():
            if name.endswith(".md"):
                for link in re.findall(r"\]\((?!https?:|#)([^)]+)\)", t):
                    self.assertTrue(os.path.exists(os.path.join(ROOT, os.path.dirname(name), link)), f"{name}: {link}")

    def test_media_carry_the_label(self):
        for n in os.listdir(os.path.join(ROOT, "media")):
            with open(os.path.join(ROOT, "media", n), "rb") as f:
                self.assertIn(b"trainedAlgorithmicMedia", f.read(), n)

    def test_commands_in_the_texts_exist(self):
        code = io.StringIO()
        with contextlib.redirect_stdout(code):
            C.main(["help"])
        known = set(re.findall(r"studio (\w+)", code.getvalue())) | {"check", "setup", "remove", "help"}
        for name, t in self.texts():
            if name.endswith(".md"):
                for c in re.findall(r"`studio (\w+)", t):
                    self.assertIn(c, known, name)


if __name__ == "__main__":
    unittest.main()
