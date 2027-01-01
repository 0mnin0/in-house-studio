# In-house Studio

AI pictures and video on the user's own PC. The skill in `.claude/skills/studio/SKILL.md` says what to do when, `docs/directing.md` decides the quality.

- Run `studio.cmd <command>` from this folder. `studio help` shows all commands.
- Everything the studio writes stays in this folder: `comfyui/`, `data/`, `projects/`, `logs/`, `profile.json`. None of it belongs in Git.
- ComfyUI listens only on 127.0.0.1. No extra nodes, no other models without asking the user.
- The licence verdict comes from `studio check`, never from your own memory.
- The user accepts terms and signs in themselves. Never ask for a password, token or code.
- The AI label stays in every file.

## Changing the code

- `studio.ps1` has to run with PowerShell 5.1 and stays plain ASCII.
- `studio/jobs.py` builds the jobs for ComfyUI, `studio/cli.py` runs them, `studio/look.py` does colour, cut and sound, `studio/models.json` knows every file and licence.
- Tests: `python -m unittest discover -s tests` and `node --test`. They need no graphics card.
- A new model needs a fixed version, a checksum, and a licence you have read today, with its link.
