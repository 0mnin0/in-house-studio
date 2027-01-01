---
name: studio
description: Sets up and runs a local AI picture and video studio on a Windows PC with an NVIDIA card (Z-Image, FLUX.3 Klein, LTX-2.5 with sound, Wan 2.2, PAN 2 through ComfyUI). Use when the user wants to set up the studio, asks what their PC can do, asks whether they may use a model for paid work, or wants a picture, clip, loop, short film or an overnight run.
---

# Studio

Run everything with `studio.cmd <command>` from the repository folder. Pass long texts as a file: `--text "@scene.txt"`, with the quotes. Talk to the user in their language, write to the models in English. Read `docs/directing.md` before the first clip, it decides the quality.

## First time

1. `studio check --country <country> --use private|own_business|client_work --revenue under_5m|under_10m|more`. Ask for what is missing in one short question.
2. Show the table as it is. Name the download size and the time. Recommend one engine for the start, not all five.
3. An engine "with conditions": show the conditions and the link. The user accepts the terms on the model page and signs in to Hugging Face themselves. Never ask for a token, password or code in the chat.
4. `studio setup --engines …` shows what it would do and changes nothing. After a clear yes, run it with `--yes`. It continues after an interruption.
   - Start it as a background command: ComfyUI comes first (2 GB, then unpacking), then the engines. With `--background` the engines go on loading even if the session is closed, `studio wait <engine>` reports when one is ready.
   - LTX-2.5 or FLUX.3 Klein: `studio setup sign-in` opens the browser, `studio setup access` tells you whether the terms are accepted.
   - Files the user already has: `--models-from <folder>` links them, `--comfyui <folder>` uses a portable ComfyUI of the same version.
5. The first picture. Once LTX-2.5 is installed: `studio measure --short`, about 10 minutes, finds the best settings for this PC.

## What the user says

| They say | Command |
|---|---|
| "Make a picture of …" | `picture --project P --name N --text … --count 3` |
| "Show me samples" | `sample --project P --name N --image I --text … --count 3` |
| "Make that one" | `shoot --project P --name N --image I --text … --seed S --look warm` |
| "As a loop" | add `--loop` |
| "Which engine is better?" | `compare --image I --text …`, for PAN 2 also `--text-pan "@scene.json"` |
| "Cut a film" | `film list.json`, pattern in `scenes/example_film.json` |
| "Do it overnight" | `night list.json --until 07:30 --background`, pattern in `scenes/example_list.json` |
| "Go on with the second picture" | `pick list.json scene=1`, the numbers are on the sheets |
| "What is running?" | `status` |
| "I want to play" | `night --stop`, otherwise `off`. The same command later continues |
| "Remove the studio" | `remove` shows the list, after a yes `remove --yes`. Projects stay unless `--with-projects` |
| "May I use this for clients?" | `check` for our engines, `node tools/cli.mjs licence <link>` for any other model |

## Rules

- Look at the contact sheet and at least three full-size frames before you show a clip. Say honestly: works, borderline or reject, and why.
- You see still frames and you can't hear sound. Ask the user to watch and listen.
- Never delete or publish anything the user hasn't approved.
- No real people, no brands, no known characters, nothing sexual.
- A licence result is quoted with its link. Say once that it isn't legal advice.
- Before a long run: power supply connected, other AI programs and games closed, 40 GB of disk space.
