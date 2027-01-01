"""Tests the installation in about a minute without making a clip. Runs at the end of "studio setup"."""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cli as C  # noqa: E402
import jobs as J  # noqa: E402

EXAMPLES = os.path.join(os.path.dirname(HERE), "scenes")


def master(file, seconds=1.5, size=(544, 960), with_sound=True):
    """A small made-up camera move with noise as sound, stored like a real master (ProRes, 10 bit)."""
    import av
    import numpy as np
    w, h = size
    y, x = np.mgrid[0:h, 0:w]
    c = av.open(file, "w", format="mov")
    v = c.add_stream("prores_ks", rate=24)
    k = v.codec_context
    k.width, k.height, k.pix_fmt, k.options = w, h, "yuv422p10le", {"profile": "3"}
    k.colorspace, k.color_primaries, k.color_trc, k.color_range = 1, 1, 1, 1
    a = c.add_stream("aac", rate=48000) if with_sound else None
    if a:
        a.codec_context.layout = "stereo"
    for i in range(int(round(seconds * 24))):
        f = np.stack([(np.sin((x + 4 * i) / 60) + 1) * 90 + 30, (np.sin((y - 3 * i) / 75) + 1) * 80 + 30, (np.sin((x + y) / 90) + 1) * 70 + 40], 2).astype(np.uint8)
        fr = av.VideoFrame.from_ndarray(f, format="rgb24").reformat(format="yuv422p10le", dst_colorspace="ITU709", dst_color_range="MPEG", threads=1)
        fr.pts = i
        for p in v.encode(fr):
            c.mux(p)
    for p in v.encode():
        c.mux(p)
    if a:
        noise = np.random.default_rng(1).normal(0, 0.03, (2, int(seconds * 48000))).astype(np.float32)
        for i in range(0, noise.shape[1], 1024):
            fr = av.AudioFrame.from_ndarray(np.ascontiguousarray(noise[:, i:i + 1024]), format="fltp", layout="stereo")
            fr.sample_rate, fr.pts = 48000, i
            for p in a.encode(fr):
                c.mux(p)
        for p in a.encode():
            c.mux(p)
    c.close()
    return file


def card():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("PyTorch doesn't see an NVIDIA card. A newer graphics driver from nvidia.com usually helps")
    return f"{torch.cuda.get_device_name(0)}, PyTorch {torch.__version__}, CUDA {torch.version.cuda}"


def short_film(folder):
    import look as L
    m = master(os.path.join(folder, "m.mov"))
    L.clip(m, os.path.join(folder, "clip.mp4"), "night")
    r = L.film({"target": os.path.join(folder, "film.mp4"), "look": "night", "scenes": [{"file": m, "to": 1.0}, {"file": m, "blend": 0.3}],
                "texts": [{"text": "Made on this PC.", "from": 0.2, "to": 1.8}]})
    L.sheet([r["file"]], os.path.join(folder, "sheet.jpg"))
    f = L.facts(r["file"])
    with open(r["file"], "rb") as b:
        if b"trainedAlgorithmicMedia" not in b.read():
            raise RuntimeError("the AI label is missing")
    return f"{f['width']} x {f['height']}, {f['frames']} frames, sound {'yes' if f['sound'] else 'no'}, AI label yes"


def scene_lists(folder=EXAMPLES):
    """Every example can be read and every job in it can be built."""
    n = 0
    for name in sorted(os.listdir(folder)):
        plan = C.read(os.path.join(folder, name)) if name.endswith(".json") else None
        for sc in (plan or {}).get("scenes", []):
            if "file" in sc:
                continue
            if not sc.get("image") and not sc.get("image_text"):
                raise ValueError(f"{name}, {sc['name']}: neither a picture nor a description of one")
            for m in sc.get("engines", ["ltx", "wan"]):
                how = plan.get("format", "portrait"), sc.get("seconds", 5)
                if m == "ltx":
                    J.ltx(sc["text"], 1, how[0], sc.get("size") or "M", how[1], image="a.png", loop=sc.get("loop", False))
                elif m == "wan":
                    J.wan(sc["text"], 1, "a.png", *how, loop=sc.get("loop", False))
                else:
                    J.pan2(sc["pan_text"], 1, *how, image="a.png")
            n += 1
    return f"{n} scenes"


def flaws(job, info):
    """Every node there? Every file in its place?"""
    nodes, files = [], []
    for k in job.values():
        d = info.get(k["class_type"])
        if not d:
            nodes.append(f"no node {k['class_type']}")
            continue
        fields = {**d["input"].get("required", {}), **(d["input"].get("optional") or {})}
        for name, value in k["inputs"].items():
            f = fields.get(name.split(".")[0])
            if f is None:
                nodes.append(f"{k['class_type']} has no input {name}")
            elif isinstance(value, str) and value.endswith(".safetensors"):
                allowed = f[0] if isinstance(f[0], list) else (f[1].get("options") if len(f) > 1 else None)
                if allowed is not None and value not in allowed:
                    files.append(f"missing {value}")
    return nodes, files


def comfyui():
    """Starts ComfyUI, unless the user is already working with it, and then leaves it running."""
    in_use = C.alive()
    C.start()
    try:
        info, s = C.ask("/api/object_info", timeout=120), C.alive()
        q = C.ask("/api/queue")
        in_use = in_use or q.get("queue_running") or q.get("queue_pending")
    finally:
        if not in_use:
            C.off()
    bad = []
    for name, (engine, job) in J.one_of_each().items():
        nodes, files = flaws(job, info)
        bad += [f"{name}: {x}" for x in nodes + (files if C.ready(engine) else [])]
    if bad:
        raise RuntimeError("; ".join(sorted(set(bad))))
    return f"{s['system'].get('comfyui_version')}, answers only on 127.0.0.1:{C.PORT}, ready: {', '.join(e['name'] for k, e in C.ENGINES.items() if C.ready(k)) or 'no engine yet'}"


def run(comfy=True):
    """Gives back the number of problems."""
    problems = 0
    folder = tempfile.mkdtemp(prefix="self_test_", dir=C.DATA)
    say = C.say
    say("\nSelf-test")
    for name, do in (("graphics card", card), ("colour, cut, text and sound", lambda: short_film(folder)), ("examples", scene_lists), ("ComfyUI", comfyui)):
        if not comfy and do in (card, comfyui):
            continue
        t = time.time()
        try:
            say(f"  ok       {name}: {do()}  ({time.time() - t:.0f} s)")
        except Exception as e:
            problems += 1
            say(f"  PROBLEM  {name}: {str(e)[:600]}")
    shutil.rmtree(folder, ignore_errors=True)
    return problems


if __name__ == "__main__":
    os.makedirs(C.DATA, exist_ok=True)
    print(json.dumps({"problems": run("--no-comfyui" not in sys.argv)}))
