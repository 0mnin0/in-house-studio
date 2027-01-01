# in-house-studio

**AI pictures and video on your own PC, run by writing to Claude Code.** It checks your PC, shows what fits, tells you what each licence says for your work, and then makes the clips.

![Four short AI clips side by side: a forest growing out of a book, a pan on fire, a village in a cup, an espresso](media/clips.webp)

*Made with this setup on a laptop with 12 GB of graphics memory. The pictures and clips are AI-generated.*

You need Windows 11, an NVIDIA card and [Claude Code](https://claude.com/claude-code). No Python, no ComfyUI experience.

## Start

1. Download this repository as a ZIP and unpack it, for example to `C:\in-house-studio`. Or clone it.
2. Open the folder in Claude Code.
3. Write: *Set up my studio. I'm in Austria and I make videos for clients.*

Before anything is downloaded you see a table like this one. It's from our laptop, with the engines already there. The conditions and their links come right below it.

```
Your PC   RTX 4080 Laptop, 12 GB  |  32 GB memory  |  21 GB disk space left  |  Windows 11

Engine         You get                Download  Fits        5 s clip      Client work,
                                                                          Austria
Z-Image Turbo  pictures               12 GB     measured    14 s/picture  yes
FLUX.3 Klein   pictures               11 GB     measured    15 s/picture  with conditions
LTX-2.5        clips with sound       41 GB     measured    1.5 min       with conditions
Wan 2.2 14B    sharper clips, silent  42 GB     measured    5.7 min       yes
PAN 2          longer clips, silent   39 GB     measured    2.5 min       yes

Measured on our laptop with an RTX 4080 and 12 GB, your times will differ. Not legal
advice. Licences read on 1 Jan 2027.
```

Only looking? Open PowerShell in the folder and type `.\studio.cmd check`. It changes nothing and downloads nothing.

## Five engines, pick what you need

| | Pictures | Clips with sound | Sharper clips, silent | Longer clips, silent |
|---|---|---|---|---|
| Model | Z-Image Turbo or FLUX.3 Klein | LTX-2.5 | Wan 2.2, 14B | PAN 2 |
| Download | 12 GB or 11 GB | 41 GB | 42 GB | 39 GB |
| One on our laptop | 14 s or 15 s | 5 s in 1.5 min | 5 s in about 6 min | 5 s in 2.5 min, 10 s in 4.8 min |
| Measured on | 3 or 42 pictures | 90 clips | 10 clips | one clip of each length |
| Licence | Apache 2.0 or with conditions | with conditions | Apache 2.0 | Apache 2.0 |

Laptop: RTX 4080 Laptop with 12 GB, 32 GB of memory, Windows 11, ComfyUI 0.50.0, 30 December 2026 to 1 January 2027, in the middle of all runs. Most of these runs, and both with PAN 2, were made with the private tool this one grew out of, with the same settings. With only 21 GB of disk space left, a clip took 1.6 to 2 min with LTX-2.5 and about 6 min with Wan 2.2. With other programs open, a picture took up to five times as long. It's the only PC we've measured. On a card with less memory nobody has tested it yet, and the table says so.

**"With conditions"** means: LTX-2.5 and FLUX.3 Klein can be used for paid work below a yearly revenue limit (10 and 5 million US dollars, affiliates counted in), published results have to be marked as AI-made (LTX-2.5 always, FLUX.3 Klein wherever the law asks for it), and you accept the terms yourself on the model page. The setup shows all conditions, the link and the date we read them. Z-Image Turbo, Wan 2.2 and PAN 2 are Apache 2.0, without a revenue limit.

## Then you write things like

- *Make three pictures of a forest growing out of an old book, warm desk lamp.*
- *Take the second one and let fog drift through the trees. Show me samples first.*
- *Make the same clip with both engines, I want to compare.*
- *Cut these three clips into a 15-second film.*
- *Work through this list overnight, stop at 7:30.*
- *I want to play now.* It stops, frees the graphics card and continues later at the same place.

Claude looks at still frames of every clip, sorts out the broken ones and tells you why. It can't hear the sound and it can't watch movement, so the last look is yours.

## What we learned on the way

- **A good first picture matters more than the video model.** Three variants, pick one, then move it.
- **Describe only what changes.** The look is already in the picture.
- **Start settings matter.** `--use-ck-attention` took a Wan 2.2 clip from 8.8 to 6.1 minutes, one clip each, so the studio uses it by default. `--fast-disk` took a 3-second LTX-2.5 test from 66 to 32 seconds with plenty of disk space, and made no clear difference with little. `studio measure` tries the settings on your PC and keeps one that is clearly faster and gives nearly the same picture.
- **Memory is the tight spot, not the graphics card.** While a clip was being made, our 32 GB were almost full at times and Windows used 10 GB of disk space and more for a while. Keep 40 GB free. Below that the studio starts ComfyUI in a low-disk mode and says so.
- **Plan for rejects.** For one 20-second film we made 42 clips and used nine.

## What it can't do

- People, hands and fast action are weak. Readable text inside a clip doesn't work.
- Things can change shape on the way, mostly in long camera moves.
- Sound only comes from LTX-2.5, and it's often very quiet.
- No Mac, no AMD.
- Paid services are still ahead in many scenes.

## Two checks for any computer

They need [Node](https://nodejs.org) 20 or newer and nothing else:

```
node tools/cli.mjs licence <model link> --country Austria --for client_work
node tools/cli.mjs file my-video.mp4 --clean
```

The first reads the licence of any model on Hugging Face and shows the lines about countries and paid work, with links. It never says "allowed". The second shows whether your prompt is still inside a finished file and can write a clean copy.

## What it puts on your PC

Everything stays in this one folder: [ComfyUI](https://github.com/Comfy-Org/ComfyUI), the models and your results. Every file comes from its official page in a fixed version and is compared with its checksum. ComfyUI only listens on your own computer. No admin rights, no autostart, no telemetry from us. `.\studio.cmd remove` shows the list first.

Finished pictures and clips carry a machine-readable AI label. Your prompt isn't in them. It stays in `logs/` on your PC.

What you write to Claude Code goes through Claude as usual, and so do the still frames it looks at.

## Licences

This repository is MIT. The models and ComfyUI are not part of it, each has its own licence: [the full table](docs/licences.md). This is not legal advice, and licences change.
