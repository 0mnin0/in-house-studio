# Directing: how the clips turn out well

Written for Claude Code, useful for people too. The texts for the models are always in English.

## From an idea to a short film

1. **Idea:** one sentence, one feeling, one closing image. Five scenes at most, 8 to 18 seconds together.
2. **Start pictures:** three variants for each scene (`picture --count 3`, or `night list.json --only pictures`). Look at them, take the best one. No video model rescues a weak start picture.
3. **Samples:** `sample`, two to four seeds for each scene. Look at the sheet and the small clips. With LTX-2.5 a sample shows the same movement as the finished clip with the same seed.
4. **Shoot:** `shoot` with the best seed. Size and decoder come from `measure`.
5. **Cut:** `film` with a cut list. Leave out the very beginning and the very end of each clip, most mistakes are there.
6. **Check** with the list below, then show it. Nothing is published without the user's yes.

## Start pictures with Z-Image Turbo or FLUX.3 Klein

- One paragraph, 60 to 120 words: kind of picture and format, place, main subject with its material, light with direction and colour, camera and depth, mood. Short prompts work too, they leave more to chance.
- Keep the main subject out of the lower middle if text will go there. Apps cover the bottom of a portrait clip.
- Put in what may move later: steam, snow, water, flames, cloth, light.
- No brands, no known characters, no real people, no readable text.
- A subject has to stay the same in several pictures: FLUX.3 Klein with `--reference first.png second.png`. The text calls them `<ref_image_0>`, `<ref_image_1>`.
- Something unwanted keeps showing up: describe the state you want ("empty lane") and not only what should be missing.

## Clips with LTX-2.5

The text only describes what changes. The look is already in the start picture.

- It always begins with: `Use the provided start image as the first frame.`
- Then one paragraph in the present tense: what the subject does, **one** camera move, what can be heard.
- Describe the sound (`Sound: ...`). Otherwise the model invents music or voices, so end with `No music, no voices.`
- Strong: calm and slow things, light, water, fog, snow, fire, material, slow camera moves.
- Weak: several people, hands at work, fast movement, readable text.
- `--hold 0.85` keeps the subject closer to the start picture, `--hold 0.55` gives more movement.
- Several shots in one go only work without a start picture: write out two to four cuts as `hard cut to ...` and name subject, place and sound again after each cut.
- More in the official guide: https://docs.ltx.io/open-source-model/usage-guides/prompting-guide

## Wan 2.2 and PAN 2

- **Wan 2.2** always needs a start picture, 2 to 5 seconds, no sound. Use the same text and leave out the sentence about sound. `--recipe slow` is the slowest and finest version.
- **PAN 2** makes 5 to 20 seconds in one piece, no sound. It needs JSON with exactly seven fields, the pattern is `scenes/example_pan.json`. The full rules are in the official ComfyUI example `video_fastpan2`, in the text box "Video prompt rewriter". Often there is a small jump right at the beginning, so leave out the first frames in the cut.

## Check before you show anything

Look at the sheet and at least three single frames in full size, then at the numbers:

- Does something change shape that should stay firm: houses, windows, tools, faces?
- Do things appear or disappear? Does text show up?
- A jump at the beginning, flicker, a soft ending? The warnings on the sheet help.
- Loops: put the last and the first frame next to each other.
- Claude can't hear the sound. Ask the user to listen for voices and music.
- Be honest: works, borderline or reject, and why.

## For social networks

- 1080 x 1920, 24 frames per second, H.264, sound up to -14 LUFS. The studio does that by itself. It raises sound by 12 dB at most, so a very quiet clip stays quieter.
- Something should happen in the first second, or a sentence should be there.
- Text only between 14 % and 78 % of the height, otherwise it is under the buttons of the app.
- Switch on the AI label of the network when you upload. The label inside the file stays in.
