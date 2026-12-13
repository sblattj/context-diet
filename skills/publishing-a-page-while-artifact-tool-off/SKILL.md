---
name: publishing-a-page-while-artifact-tool-off
description: "Publish or update a claude.ai Artifact page when the Artifact tool is off to save ~12-16k start tokens: a throwaway side session publishes the file and prints the URL. Use for: No such tool available: Artifact, publish this page, update the artifact."
---

```bash
cdiet artifact publish page.html --model MODEL_ID                 # new artifact, prints URL (~17s)
cdiet artifact publish page.html <artifact-url> --model MODEL_ID  # update in place
cdiet artifact status                                             # how Artifact is switched off (exit 1 if not clean)
```

- Keep it off with `export CLAUDE_CODE_DISABLE_ARTIFACT=1` in the shell rc. Never `enableArtifact: false` in settings.json: nothing overrides it, and live sessions hot-reload it.
- MODEL command: `--model` is required (bare `haiku` is refused), `--deadline SECS` (default 180; `--timeout` is the old name), `--dry-run` prints the side-session command and runs nothing. `ANTHROPIC_API_KEY` is stripped unless `--keep-api-key`. It runs on its own private tmux socket; a missing tmux, a tmux failure or no URL exits 3.
- `cdiet` is `${CLAUDE_PLUGIN_ROOT}/cdiet` unless installed (`uv tool install`).
- Env: `PUBLISH_CWD` (a trusted dir), `LAUNCH_SHELL="zsh -ic"` if `claude` is a shell function.
- No comment auto-replies: the side session exits after publishing.
