# Licences

Read on 1 January 2027, each one at the version linked here. Licences change, and this is not legal advice. The same data is in [`studio/models.json`](../studio/models.json), and `studio check` takes its verdict from there.

## Engines

| Engine | Part | From | Licence | Read at |
|---|---|---|---|---|
| Z-Image Turbo | picture model | Tongyi-MAI/Z-Image-Turbo | Apache 2.0 | [model card, line 2](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo/blob/f332072aa78be7aecdf3ee76d5c247082da564a6/README.md) |
| | text part | Qwen/Qwen3-4B | Apache 2.0 | [LICENSE](https://huggingface.co/Qwen/Qwen3-4B/blob/1cfa9a7208912126459214e8b04321603b3df60c/LICENSE) |
| | picture decoder | black-forest-labs/FLUX.1-schnell | Apache 2.0 | [model card, lines 4 and 24](https://huggingface.co/black-forest-labs/FLUX.1-schnell/blob/169573f54945f633efbe126a40a5676b4228363c/README.md) |
| FLUX.3 Klein | all three files | black-forest-labs/flux-3-image-klein-comfy | FLUX Kommunity License 1.0 | [LICENSE.md](https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/blob/09192d1abae1e57e1a2fcbc5b701cd1d9e2abd51/LICENSE.md) |
| LTX-2.5 | all six files | Lightricks/LTX-2.5 | LTX-2.x Community License, amended 11 November 2026 | [LICENSE-2_x](https://github.com/Lightricks/LTX-2/blob/b01610b54a9bdb30dba93335257f8226cfacc791/LICENSE-2_x) |
| Wan 2.2 14B | both video models, decoder | Wan-AI/Wan2.2-I2V-A14B | Apache 2.0 | [model card, lines 2 and 225](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B/blob/206a9ee1b7bfaaf8f7e4d81335650533490646a3/README.md) |
| | speed files | lightx2v/Wan2.2-Distill-Loras | Apache 2.0 | [model card, lines 2 and 32](https://huggingface.co/lightx2v/Wan2.2-Distill-Loras/blob/57adea585d1d21085e2dfc91ce3c7b646cdd9345/README.md) |
| | text part | google/umt5-xxl | Apache 2.0 | [model card, line 108](https://huggingface.co/google/umt5-xxl/blob/66cb9e7e85526fe440a945569e42c72fb6cbc0ad/README.md) |
| | enlarging, RelayVSR | lightx2v/RelayVSR_X2 | Apache 2.0 | [model card, line 11](https://huggingface.co/lightx2v/RelayVSR_X2/blob/bdaba6f33b6ec0b7f8a7d0c32c871e2539d1193b/README.md), and the [LICENSE](https://huggingface.co/kopper/RelayVSR/blob/751954dc8adf34aa1d636a39fc548b9089703c85/LICENSE) of the original |
| | smoother movement, FILM | google-research/frame-interpolation | Apache 2.0 | [LICENSE](https://github.com/google-research/frame-interpolation/blob/69f8708f08e62c2edf46a27616a4bfcf083e2076/LICENSE) |
| PAN 2 | video model, fast version | IFM/FastPAN2 | Apache 2.0 | [model card](https://huggingface.co/IFM/FastPAN2/blob/b2f91665df6f28e4427f21fcf3a6d01a71a2e8ae/README.md), and the [LICENSE](https://huggingface.co/IFM/PAN2/blob/1f05a63ff668ba1489e94e8969fa3c9d848a5313/LICENSE) of PAN 2 |
| | text part | Qwen/Qwen3.5-9B | Apache 2.0 | [LICENSE](https://huggingface.co/Qwen/Qwen3.5-9B/blob/c202236235762e1c871ad0ccb60c8ee5ba337b9a/LICENSE) |
| | decoder | Wan-AI/Wan2.2-TI2V-5B | Apache 2.0 | [model card](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B/blob/921dbaf3f1674a56f47e83fb80a34bac8a8f203e/README.md) |

Most files are downloaded in the versions that Comfy-Org has prepared for ComfyUI. The licence of the original model counts, so that is the one linked here. Repository, fixed version and checksum of every file are in `studio/models.json`.

## The two engines with conditions, in our words

The linked text counts, not this summary.

### LTX-2.5

- **Revenue:** paid use without a fee is for companies below 10 million US dollars a year, with all companies under common control counted together (1.6, 2.1). From there on a paid licence is needed: licensing@ltx.io. Purely private use and tests have an exception (2.2).
- **Label:** you have to say clearly that published results are machine-generated (Attachment A, 5). Labels and watermarks in the files may not be removed (section 6 and Attachment A, 19).
- **Not allowed for paid use:** training or improving other AI models with it (Attachment A, 18).
- **Not allowed without a separate licence:** a product or service that competes with the maker's own (Attachment A, 20).
- **Not allowed at all:** deceiving or harming people, imitating real people without their consent, military use and more (Attachment A). The maker's [use policy](https://static.lightricks.com/legal/ltx-acceptable-use-policy.pdf) is part of the licence, can change, and also excludes sexual content. We read the version of 3 November 2026.
- **Countries:** not for people or companies in countries under comprehensive sanctions (7). The text doesn't name them, so `studio check` says `unclear` for Belarus, Cuba, Iran, North Korea, Russia and Syria. That list is ours, not the maker's.
- **Access:** you accept the terms on the [model page](https://huggingface.co/Lightricks/LTX-2.5). The maker gets your contact details and may use them for marketing, which you can object to.

### FLUX.3 Klein

- **Private use:** allowed as long as no payment of any kind comes from it, directly or indirectly (1.c).
- **Revenue:** paid use of the results is for people and companies below 5 million US dollars a year, affiliates included (1.e, 2.a). Otherwise you need a licence from [bfl.ai](https://bfl.ai/licensing) (2.b).
- **Check every result** before you pass it on, or use a content filter, and say that it is AI-made wherever the law asks for it (2.e). The studio has no filter, so looking is your job.
- **Not allowed:** violating the rights of others, surveillance, biometric or military use and more (4.a). Neither the model nor its results may be used to improve an AI model that does something similar (4.b).
- **Countries:** same rule and same list as above (4.g).
- **Access:** you accept the terms on the [model page](https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy).

## What Apache 2.0 asks for

Paid work is allowed, without a revenue limit. If you pass on the model files themselves, the licence text and notices go with them. The makers of Wan 2.2 and PAN 2 ask for responsible use in their model cards, and the makers of PAN 2 ask you to say that results are AI-made where they could mislead.

## Programs

| Program | Licence | Read at |
|---|---|---|
| ComfyUI 0.50.0 | GPL 3.0 | [LICENSE](https://github.com/Comfy-Org/ComfyUI/blob/v0.50.0/LICENSE) |
| Inter, the font in films | SIL Open Font License 1.1 | [`studio/font/LICENSE-Inter.txt`](../studio/font/LICENSE-Inter.txt) |
| This repository | MIT | [LICENSE](../LICENSE) |

ComfyUI is downloaded from its official release page and runs as a separate program. It is not part of this repository.
