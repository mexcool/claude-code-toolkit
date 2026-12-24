---
name: verify
description: Check a change to this toolkit end to end before committing it - manifests, tests, the Codex installer, and the changed skill or script driven for real. Use before each commit, and when asked to verify or test a change here.
---

# Verify a toolkit change

There is no CI, so this is the only check a change gets. Run step 1 for every change and the rows of step 2 that match the diff. Then try to break what you changed: no arguments, a missing tool, a second run.

## 1. Every change

```bash
python3 -m unittest discover -s tests
git grep -lE '^#!.*\b(ba)?sh\b' | xargs uvx -q --from shellcheck-py shellcheck -S error
for p in . plugins/*/; do claude plugin validate "$p" 2>&1 | grep -A 2 '✘ Found'; done    # errors only
codex_home=$(mktemp -d)
CODEX_HOME=$codex_home ./install-codex.sh && CODEX_HOME=$codex_home ./install-codex.sh | tail -1    # the second run links 0
rm -r "$codex_home"
```

`claude plugin validate` fails on `main` too, for `.` and `plugins/claude-dev-tools`, because names starting with `claude-` are reserved. Any other error is yours. Without the `claude` CLI, check that the changed JSON parses and say that the manifests weren't validated.

Then read the diff for what a public repo must not show, with the `grep` in `AGENTS.md`'s "Public Repository" section.

## 2. By what changed

| Changed | Check |
|---|---|
| `ticket-orchestrator/scripts/mux.sh`, `agent.lua` | Drive a real agent, below. The tests cover only `app-lead`, with a fake `hc`. |
| another script | Run it for real, read-only where it can write. The Python ones declare their own dependencies: `uv run <script> …`. |
| a `SKILL.md` or brief | Follow the changed instruction yourself: run its commands, open its links and relative paths. |
| anything under `plugins/<name>/` | `version` in its `plugin.json` is bumped. For the orchestrator, the footer of `docs/ticket-orchestrator.html` has the same version. |
| `docs/*.html` | Open the page in a browser, or say that you didn't. |

### Drive mux.sh

Run it from inside herdr, Rex or the herdr app. It opens two panes next to yours, starts a small agent, and closes them:

```bash
mux=plugins/prompts/skills/ticket-orchestrator/scripts/mux.sh
read -r a b <<<"$("$mux" columns "$PWD")"
"$mux" start "$a" verify-mux claude "claude --model haiku"
"$mux" prompt verify-mux "Reply with only the sum of 123 and 456." 120    # prints the state: done or idle
"$mux" read verify-mux | grep 579    # not in the prompt, which the screen shows too
"$mux" wait verify-mux settled 20
"$mux" close verify-mux; "$mux" close "$b"
```

If a step fails, still close `$a` and `$b`. `mux.sh` has one implementation per multiplexer and this drives only the one you are in: name the ones you didn't drive in your report.

## Report

List each command you ran with its result, and what you couldn't check and why. Don't call the change verified if a step that applies was skipped.
