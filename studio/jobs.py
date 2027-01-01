"""Builds every job for ComfyUI. Pure functions, standard library only.

The jobs follow the official examples of ComfyUI 0.50.0. A result is sent as {"prompt": job}
to POST /api/prompt. Start pictures are in the "input" folder of ComfyUI.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
RATE = 24
FORMATS = ("portrait", "landscape", "feed", "square")

# LTX starts at half size, so every side can be divided by 64.
SIZES = {
    "portrait":  {"S": (576, 1024), "M": (768, 1344), "L": (1088, 1920)},
    "landscape": {"S": (1024, 576), "M": (1344, 768), "L": (1920, 1088)},
    "feed":      {"S": (640, 832),  "M": (832, 1024), "L": (1088, 1344)},
    "square":    {"S": (704, 704),  "M": (960, 960),  "L": (1088, 1088)},
}
# Start pictures may be larger than the clip, that keeps detail.
FLUX_SIZES = {"portrait": (1152, 2048), "landscape": (2048, 1152), "feed": (1280, 1600), "square": (1440, 1440)}
ZIMAGE_SIZES = {"portrait": (1088, 1920), "landscape": (1920, 1088), "feed": (1088, 1360), "square": (1280, 1280)}

LTX = {
    "model": "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
    "text": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
    "vae_fine": "ltx-2.5-video-vae-bf16.safetensors",
    "vae_light": "ltx-2.5-video-vae-conv-bf16.safetensors",
    "audio": "ltx-2.5-audio-vae-bf16.safetensors",
    "upscaler": "ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
}
LTX_NEGATIVE = "pc game, console game, video game, cartoon, childish, ugly"
STAGE_1 = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
STAGE_2 = "0.85, 0.7250, 0.4219, 0.0"


def node(class_type, **inputs):
    """One node. Inputs with a dot in their name come in through the dictionary _."""
    extra = inputs.pop("_", {})
    return {"class_type": class_type, "inputs": {**inputs, **extra}}


def frames_for(seconds, rate=RATE):
    """LTX always makes 8 x n + 1 frames."""
    return int(round(seconds * rate)) // 8 * 8 + 1


def save(images, name, rate=RATE, audio=None, master=True):
    """Master: ProRes with 10 bit, so colour work leaves no bands. Otherwise a small MP4 to look at."""
    v = node("CreateVideo", images=images, fps=rate, bit_depth=10 if master else 8, chroma_subsampling="422" if master else "420")
    if audio:
        v["inputs"]["audio"] = audio
    if master:
        s = node("SaveVideo", video=["900", 0], filename_prefix=name, format="mov", _={"format.codec": "prores"})
    else:
        s = node("SaveVideo", video=["900", 0], filename_prefix=name, format="mp4",
                 _={"format.codec": "h264", "format.codec.encoding": "re-encode", "format.codec.encoding.crf": 18})
    return {"900": v, "901": s}


# ------------------------------------------------------------------ Pictures

def picture_zimage(text, seed, format="portrait", name="studio/picture", references=()):
    """Z-Image Turbo."""
    if references:
        raise ValueError("Reference pictures only work with FLUX.3 Klein (--engine flux)")
    w, h = ZIMAGE_SIZES[format]
    return {
        "1": node("UNETLoader", unet_name="z_image_turbo_int8_convrot.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name="qwen_3_4b_fp8_mixed.safetensors", type="lumina2", device="default"),
        "3": node("VAELoader", vae_name="ae.safetensors"),
        "4": node("CLIPTextEncode", clip=["2", 0], text=text),
        "5": node("ConditioningZeroOut", conditioning=["4", 0]),
        "6": node("EmptySD3LatentImage", width=w, height=h, batch_size=1),
        "7": node("ModelSamplingAuraFlow", model=["1", 0], shift=3.0),
        "8": node("KSampler", model=["7", 0], positive=["4", 0], negative=["5", 0], latent_image=["6", 0], seed=seed, steps=8, cfg=1.0,
                  sampler_name="res_multistep", scheduler="simple", denoise=1.0),
        "9": node("VAEDecode", samples=["8", 0], vae=["3", 0]),
        "10": node("SaveImage", images=["9", 0], filename_prefix=name),
    }


def picture_flux(text, seed, format="portrait", name="studio/picture", references=(), steps=16):
    """FLUX.3 Klein. With references (up to 10 pictures) a subject stays the same, the text calls them <ref_image_0>, <ref_image_1> ..."""
    w, h = FLUX_SIZES[format]
    if len(references) > 10:
        raise ValueError("Ten reference pictures at most")
    g = {
        "1": node("UNETLoader", unet_name="flux3-image-klein-int8-convrot.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name="qwen3vl_4b_int8_convrot.safetensors", type="flux3", device="default"),
        "3": node("VAELoader", vae_name="flux2-vae.safetensors"),
        "4": node("CLIPTextEncode", clip=["2", 0], text=text),
        "5": node("CLIPTextEncode", clip=["2", 0], text=""),
        "6": node("EmptyFlux2LatentImage", width=w, height=h, batch_size=1),
    }
    pos, neg = ["4", 0], ["5", 0]
    if references:
        g["5"] = node("ConditioningZeroOut", conditioning=["4", 0])
        refs = {}
        for i, file in enumerate(references):
            g[str(20 + i)] = node("LoadImage", image=file)
            refs[f"images.image{i}"] = [str(20 + i), 0]
        g["7"] = node("ReferenceMultiLatent", positive=pos, negative=neg, vae=["3", 0], resolution="resize", _={"resolution.megapixels": 1.0, **refs})
        pos, neg = ["7", 0], ["7", 1]
    g["8"] = node("KSampler", model=["1", 0], positive=pos, negative=neg, latent_image=["6", 0], seed=seed, steps=steps, cfg=1.0,
                  sampler_name="euler", scheduler="simple", denoise=1.0)
    g["9"] = node("VAEDecode", samples=["8", 0], vae=["3", 0])
    g["10"] = node("SaveImage", images=["9", 0], filename_prefix=name)
    return g


PICTURES = {"zimage": picture_zimage, "flux": picture_flux}


# ------------------------------------------------------------------ LTX-2.5, picture and sound together

def ltx(text, seed, format="portrait", size="M", seconds=5, name="studio/clip", image=None, end_image=None, loop=False,
        sample=False, decoder="fine", hold=0.7, negative=LTX_NEGATIVE, sound=True, tiles=(512, 64, 64, 16), rate=RATE):
    """One clip.

    image      start picture (file name in the input folder). Without it the clip comes from the text alone.
    end_image  the clip ends on this picture
    loop       the clip ends on its own start picture, for endless loops
    sample     stage 1 only, at half size. Movement and sound are the same as in the finished clip with the same seed.
    decoder    "fine" (sharper) or "light" (faster, needs less memory)
    hold       how tightly stage 1 sticks to the start picture. Below 0.7 gives more movement, above it more calm.
    """
    W, H = SIZES[format][size]
    n = frames_for(seconds, rate)
    if loop and not image:
        raise ValueError("A loop needs a start picture")
    if loop and end_image:
        raise ValueError("Either a loop or an end picture")
    g = {
        "1": node("UNETLoader", unet_name=LTX["model"], weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=LTX["text"], type="ltxv", device="default"),
        "3": node("VAELoader", vae_name=LTX["vae_light" if sample or decoder == "light" else "vae_fine"]),
        "4": node("VAELoader", vae_name=LTX["audio"]),
        "5": node("CLIPTextEncode", clip=["2", 0], text=text),
        "6": node("CLIPTextEncode", clip=["2", 0], text=negative),
        "7": node("LTXVConditioning", positive=["5", 0], negative=["6", 0], frame_rate=rate),
        "8": node("EmptyLTXVLatentVideo", width=W // 2, height=H // 2, length=n, batch_size=1),
        "9": node("LTXVEmptyLatentAudio", audio_vae=["4", 0], frames_number=n, frame_rate=rate, batch_size=1),
        "10": node("ManualSigmas", sigmas=STAGE_1),
        "11": node("KSamplerSelect", sampler_name="euler_ancestral"),
        "12": node("RandomNoise", noise_seed=seed),
    }

    def prepared(file, nr):
        g[nr] = node("LoadImage", image=file)
        g[nr + "1"] = node("ResizeImageMaskNode", input=[nr, 0], resize_type="scale dimensions", scale_method="lanczos",
                           _={"resize_type.width": W, "resize_type.height": H, "resize_type.crop": "center"})
        g[nr + "2"] = node("LTXVPreprocess", image=[nr + "1", 0], img_compression=18)
        return [nr + "2", 0]

    start = prepared(image, "30") if image else None
    end = prepared(end_image, "31") if end_image else (start if loop else None)

    def stage(latent, audio_latent, sigmas, noise, strength, nr):
        """Put in the start picture, add the end picture as a goal, calculate, take it apart again."""
        pos, neg = ["7", 0], ["7", 1]
        if start:
            g[nr + "0"] = node("LTXVImgToVideoInplace", vae=["3", 0], image=start, latent=latent, strength=strength, bypass=False)
            latent = [nr + "0", 0]
        if end:
            g[nr + "1"] = node("LTXVAddGuide", positive=pos, negative=neg, vae=["3", 0], latent=latent, image=end, frame_idx=-1, strength=0.7)
            pos, neg, latent = [nr + "1", 0], [nr + "1", 1], [nr + "1", 2]
        if sound:
            g[nr + "2"] = node("LTXVConcatAVLatent", video_latent=latent, audio_latent=audio_latent)
            latent = [nr + "2", 0]
        g[nr + "3"] = node("LTXVDualCFGGuider", model=["1", 0], positive=pos, negative=neg, video_cfg=1.0, audio_cfg=1.0)
        g[nr + "4"] = node("SamplerCustomAdvanced", noise=noise, guider=[nr + "3", 0], sampler=["11", 0], sigmas=sigmas, latent_image=latent)
        video, audio = [nr + "4", 0], None
        if sound:
            g[nr + "5"] = node("LTXVSeparateAVLatent", av_latent=[nr + "4", 0])
            video, audio = [nr + "5", 0], [nr + "5", 1]
        if end:
            g[nr + "6"] = node("LTXVCropGuides", positive=pos, negative=neg, latent=video)
            video = [nr + "6", 2]
        return video, audio

    video, audio = stage(["8", 0], ["9", 0], ["10", 0], ["12", 0], hold, "5")
    if not sample:
        g["13"] = node("LatentUpscaleModelLoader", model_name=LTX["upscaler"])
        g["14"] = node("LTXVLatentUpsampler", samples=video, upscale_model=["13", 0], vae=["3", 0])
        g["15"] = node("ManualSigmas", sigmas=STAGE_2)
        g["16"] = node("RandomNoise", noise_seed=42)
        video, audio = stage(["14", 0], audio, ["15", 0], ["16", 0], 1.0, "6")

    a, b, c, d = tiles
    g["70"] = node("VAEDecodeTiled", samples=video, vae=["3", 0], tile_size=a, overlap=b, temporal_size=c, temporal_overlap=d)
    if audio:
        g["71"] = node("LTXVAudioVAEDecode", samples=audio, audio_vae=["4", 0])
    g.update(save(["70", 0], name, rate, ["71", 0] if audio else None, master=not sample))
    return g


# ------------------------------------------------------------------ Wan 2.2 14B, silent

# The negative prompt that the makers of Wan ship with the model, unchanged.
WAN_NEGATIVE = "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"
WAN = {
    "high": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "low": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
    "high_speed": "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022_comfyui.safetensors",
    "low_speed": "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors",
}
WAN_SIZES = {"portrait": (544, 960), "landscape": (960, 544), "feed": (544, 672), "square": (720, 720)}
# Each part: expert, with speed file, guidance, up to step
WAN_RECIPES = {
    "sample": (4, (("high", True, 1.0, 2), ("low", True, 1.0, 4))),
    "good": (8, (("high", False, 3.5, 2), ("high", True, 1.0, 4), ("low", True, 1.0, 8))),
    "slow": (20, (("high", False, 3.5, 10), ("low", False, 3.5, 20))),
}


def wan(text, seed, image, format="portrait", seconds=5, name="studio/clip", end_image=None, loop=False, recipe="good"):
    """Always from a start picture. 16 frames per second, wan_finish() then takes care of size and frame rate."""
    if not image:
        raise ValueError("Wan 2.2 needs a start picture (--image)")
    w, h = WAN_SIZES[format]
    n = int(round(seconds * 16)) // 4 * 4 + 1
    steps, parts = WAN_RECIPES[recipe]
    g = {
        "1": node("CLIPLoader", clip_name="umt5_xxl_fp8_e4m3fn_scaled.safetensors", type="wan", device="default"),
        "2": node("VAELoader", vae_name="wan_2.1_vae.safetensors"),
        "3": node("LoadImage", image=image),
        "5": node("CLIPTextEncode", clip=["1", 0], text=text),
        "6": node("CLIPTextEncode", clip=["1", 0], text=WAN_NEGATIVE),
    }
    base = dict(positive=["5", 0], negative=["6", 0], vae=["2", 0], width=w, height=h, length=n, batch_size=1, start_image=["3", 0])
    if end_image or loop:
        if end_image:
            g["4"] = node("LoadImage", image=end_image)
        g["7"] = node("WanFirstLastFrameToVideo", **base, end_image=["4", 0] if end_image else ["3", 0])
    else:
        g["7"] = node("WanImageToVideo", **base)
    latent, begin = ["7", 2], 0
    for i, (expert, speed, cfg, until) in enumerate(parts):
        p = "4" if expert == "high" else "5"
        g.setdefault(p + "0", node("UNETLoader", unet_name=WAN[expert], weight_dtype="default"))
        source = [p + "0", 0]
        if speed:
            g.setdefault(p + "1", node("LoraLoaderModelOnly", model=source, lora_name=WAN[expert + "_speed"], strength_model=1.0))
            source = [p + "1", 0]
        m = p + ("3" if speed else "2")
        g.setdefault(m, node("ModelSamplingSD3", model=source, shift=5.0))
        last = i == len(parts) - 1
        g[f"6{i}"] = node("KSamplerAdvanced", model=[m, 0], positive=["7", 0], negative=["7", 1], latent_image=latent,
                          add_noise="disable" if i else "enable", noise_seed=seed, steps=steps, cfg=cfg, sampler_name="euler", scheduler="simple",
                          start_at_step=begin, end_at_step=10000 if last else until, return_with_leftover_noise="disable" if last else "enable")
        latent, begin = [f"6{i}", 0], until
    g["70"] = node("VAEDecode", samples=latent, vae=["2", 0])
    g.update(save(["70", 0], name, 16))
    return g


def wan_finish(file, name="studio/clip_large"):
    """Twice the size with RelayVSR and 48 instead of 16 frames per second with FILM. 48 later becomes exactly 24, without stutter."""
    return {
        "1": node("LoadVideo", file=file),
        "2": node("GetVideoComponents", video=["1", 0]),
        "10": node("UNETLoader", unet_name="relayvsr_x2_lightx2v_int8_convrot.safetensors", weight_dtype="default"),
        "11": node("VAELoader", vae_name="relayvsr_flash_vae_x2_fp32.safetensors"),
        "12": node("RelayVSRConditioning", model=["10", 0], images=["2", 0]),
        "13": node("KSampler", model=["10", 0], positive=["12", 0], negative=["12", 0], latent_image=["12", 1], seed=42, steps=1, cfg=1,
                   sampler_name="euler", scheduler="simple", denoise=1),
        "14": node("VSRDecode", vae=["11", 0], samples=["13", 0], images=["2", 0], detail=1),
        "35": node("FrameInterpolationModelLoader", model_name="film_net_fp16.safetensors"),
        "36": node("FrameInterpolate", interp_model=["35", 0], images=["14", 0], multiplier=3),
        **save(["36", 0], name, 48),
    }


# ------------------------------------------------------------------ PAN 2 in its fast version, silent

PAN_SIZES = {"portrait": (704, 1248), "landscape": (1248, 704), "feed": (832, 1056), "square": (928, 928)}
PAN_FIELDS = ["video_style", "lighting", "perspective_view", "subjects_lifecycle", "init_frame_visual_description", "events", "quality"]


def pan2(description, seed, format="portrait", seconds=5, name="studio/clip", image=None):
    """5 to 20 seconds in one piece. "description" is JSON with the fields of PAN 2 (see docs/directing.md), not plain text."""
    if isinstance(description, str):
        try:
            description = json.loads(description)
        except ValueError:
            raise ValueError("PAN 2 needs its description as JSON, see docs/directing.md") from None
    if list(description) != PAN_FIELDS:
        raise ValueError("The PAN 2 description needs exactly these fields in this order: " + ", ".join(PAN_FIELDS))
    w, h = PAN_SIZES[format]
    n = 4 * -(-int(round(seconds * 24)) // 4) + 1
    with open(os.path.join(HERE, "pan2_negative.txt"), encoding="utf-8") as f:
        negative = f.read().format(a=float(seconds))
    g = {
        "1": node("UNETLoader", unet_name="fastpan2_int8_convrot.safetensors", weight_dtype="default"),
        "2": node("BlockSparseAttention", model=["1", 0], selection="vsa", start_percent=0.0, end_percent=1.0, dense_blocks="", min_tokens=12288,
                  extra_tokens=256, sink_conditioning="exact_kv_and_rows", verbose=False, _={"selection.keep_percent": 10}),
        "3": node("CLIPLoader", clip_name="qwen3.5_9b_int8_convrot.safetensors", type="pan2", device="default"),
        "4": node("VAELoader", vae_name="wan2.2_vae.safetensors"),
        "5": node("CLIPTextEncode", clip=["3", 0], text=json.dumps(description, ensure_ascii=False, separators=(",", ":"))),
        "6": node("CLIPTextEncode", clip=["3", 0], text=negative),
        "7": node("Wan22ImageToVideoLatent", vae=["4", 0], width=w, height=h, length=n, batch_size=1),
        "8": node("KSampler", model=["2", 0], positive=["5", 0], negative=["6", 0], latent_image=["7", 0], seed=seed, steps=8, cfg=1.0,
                  sampler_name="euler", scheduler="simple", denoise=1.0),
        "70": node("VAEDecodeTiled", samples=["8", 0], vae=["4", 0], tile_size=512, overlap=64, temporal_size=64, temporal_overlap=8),
    }
    if image:
        g["9"] = node("LoadImage", image=image)
        g["7"]["inputs"]["start_image"] = ["9", 0]
    g.update(save(["70", 0], name, 24))
    return g


def one_of_each():
    """Every kind of job once, for the self-test and the tests: {name: (engine, job)}"""
    pan = {x: "x" for x in PAN_FIELDS}
    return {
        "zimage": ("zimage", picture_zimage("t", 1)), "flux": ("flux", picture_flux("t", 1)), "flux with references": ("flux", picture_flux("t", 1, references=["a.png", "b.png"])),
        "ltx": ("ltx", ltx("t", 1)), "ltx loop": ("ltx", ltx("t", 1, image="a.png", loop=True)), "ltx light": ("ltx", ltx("t", 1, image="a.png", end_image="b.png", decoder="light")),
        "ltx sample, silent": ("ltx", ltx("t", 1, sample=True, sound=False)),
        "wan": ("wan", wan("t", 1, "a.png")), "wan loop, slow": ("wan", wan("t", 1, "a.png", loop=True, recipe="slow")), "wan sample": ("wan", wan("t", 1, "a.png", recipe="sample")),
        "wan finish": ("wan", wan_finish("a.mov")), "pan2": ("pan2", pan2(pan, 1, image="a.png")),
    }
