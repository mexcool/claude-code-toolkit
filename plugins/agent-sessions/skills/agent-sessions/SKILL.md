---
name: agent-sessions
description: "Find, search, and resume Claude Code and Codex agent sessions after a terminal or multiplexer dies. Use when asked to recover lost agents, find which session worked on a ticket or PR, list what ran recently, or produce copy-paste commands to cd into a worktree and resume the right session."
version: 0.4.0
---

# Agent Sessions

Recover parallel agents after the terminal dies. Both CLIs keep every session as a JSONL transcript on disk, so nothing is ever lost — the problem is only ever *finding* the right id and the cwd it belongs to.

## The one rule

**Check for a live process before you resume anything.** A multiplexer dying usually does not kill the agents underneath it. Two processes on one transcript corrupt it.

- Process alive → **reattach** the multiplexer.
- Process gone → **resume** with the printed command.

`list` makes that split for you, and puts the sessions that were still open when their process died under CRASHED.

## Usage

Run the script from this skill's own directory — the agent is told that base path when the skill loads, so use it rather than a hardcoded location:

```bash
S=<this-skill-dir>/scripts/agent-sessions.py

uv run $S list                       # last 24h, split live vs resumable (default)
uv run $S list --hours 72 --repo myrepo
uv run $S list --json                # machine-readable

uv run $S find PROJ-123              # which transcript owns this ticket / PR / string
uv run $S find 4821 --hours 720 --top 5

uv run $S show 9f3c1a2b --limit 5    # read a transcript's human turns (id prefix ok)
```

## What `list` prints

```
LIVE under herdr — reattach with `herdr`, do NOT resume:

  claude  working  ws:t5   Refactor the payment retry path
  codex   idle     ws:t4   my-feature-worktree

RUNNING (2) — process still up, reattach:

  [claude] PROJ-123  pid 41207  4m ago
    9f3c1a2b-…  ·  /home/you/code/myrepo

CRASHED (1) — open when their process died, resume these:

  # checkout-review · PROJ-789 [main] · 9h ago · 3.2 MB
  # last: ok, post the review
  cd /home/you/code/myrepo && \
  claude --resume 7be0c512-…

RESUMABLE (6) — last 24h, newest first:

  # PROJ-456 [fix/checkout-timeout] · 2h ago · 1.9 MB
  # last: prek failed..
  cd /home/you/code/myrepo/.worktrees/checkout && \
  claude --resume 4d81ba07-…
```

One decision: anything under LIVE/RUNNING gets **reattached**, anything under CRASHED or RESUMABLE gets the **command below it**, pasted into a shell. CRASHED answers "which agents did I lose?"; its lines lead with the session's name, which usually matches the tab it ran in.

Relay those command lines verbatim — they are the deliverable, and the user copies them by hand. Each carries the branch and the last human turn so sessions are tellable apart.

The `cd` is **required**: `codex resume` filters its picker by cwd, and Claude keys sessions by the directory the session *started* in.

If the user launches these CLIs through wrapper aliases (extra flags, a different auth env), set `AGENT_SESSIONS_CLAUDE_CMD` / `AGENT_SESSIONS_CODEX_CMD` and the printed lines use those instead. Aliases are fine here — the lines are pasted into an interactive shell. Lines for the herdr app use `AGENT_SESSIONS_HC_CODEX_CMD` for Codex (default `codex --no-daemon`), because `--no-daemon` cannot be combined with a wrapper that adds `--remote`. Keep permission flags out of it: without one, Codex restores each thread's own approval and sandbox settings. Each line carries the session's model (and Codex's effort), so the resumed agent keeps it.

## Where things live

```
~/.claude/projects/<slugified-start-cwd>/<session-uuid>.jsonl
    └── <session-uuid>/subagents/agent-<id>.jsonl     # subagent transcripts
~/.codex/sessions/YYYY/MM/DD/rollout-<iso-ts>-<uuid>.jsonl   # .jsonl.zst after about a week
~/.codex/session_index.jsonl                          # id → thread_name, partial
~/.claude/sessions/<pid>.json    # one per running claude: session id, start cwd, name;
                                 # deleted on a clean exit, so a leftover marks a crash
```

## Multiplexers

Agents are usually hosted in a multiplexer — tmux, cmux, herdr or the herdr app. When one dies its agents normally survive as orphaned processes, so a failing `tmux ls` is not proof the work is gone. Check `ps` first; `list` does.

`list` folds in `herdr agent list` when that binary is present. There, `herdr tab list` shows every tab and marks dead agents as `agent_status: "unknown"` — those are the ones that need resuming. It also folds in `hc ls` when the herdr app's core (`hc`) is installed: every agent terminal there, with its workspace and tab.

To put a crashed agent back in its old tab, send its printed line into that pane: `herdr pane run <pane> '<line>'`, or `tmux send-keys -t <pane> '<line>' Enter`. In the herdr app, start a new terminal for it only when its old one is gone: `hc run --bg --no-parent --label herdr.space=<space> --label herdr.tab=tb<32 random hex> --name <name> --cwd <dir> <command> --resume <id>`. Copy `<space>` from your own terminal's labels (`hc get $HC_TERMINAL_ID`). The app shows a terminal only when it carries both labels, and an unused tab id opens a new tab. `--no-parent` keeps it from being listed under you and ending when you do. `hc run` starts the program directly, not through a shell, so pass the real command and flags rather than an alias. Quit an agent there with `hc keys <t> ctrl+c ctrl+c`: `hc send` delivers text as a message, so `/exit` would not run. Ask the user which ones first. Some were left open only by accident.

herdr 0.9+ relaunches agents itself after a restart, but only sessions that reported their id through its hook since it was installed. It uses the stock `claude --resume`, so those agents come back in the default permission mode, without the flags of the user's launch command. CRASHED lists the ones herdr did not bring back. If a relaunched agent needs different flags, quit it and resume it with the printed line.

After a restart the herdr app (core 0.1.23+) brings every terminal back in place, with its tab, its parent and the agent's last folder, running the resume command its program reported. A terminal whose program reported none comes back as a shell. That happens to terminals opened before 0.1.23, and to sessions that never report: a launch flag the CLI does not list, plain `codex` on the shared daemon, or a Claude session with no prompt yet. Under CRASHED, `list` names the terminal each lost agent belongs to and prints `hc send <t> '<line>'`. It only suggests typing into a foreground shell. If a Codex picker is open, select the session there instead. A terminal belongs to a session when its folder matches and its name, `mux.name` label or tab title matches the session's name or Claude's generated title. Codex leaves no crash record, so under the app a shell whose name matches a Codex thread's name counts as a lost Codex agent, if the thread was last active before the current run began. A thread whose name a live agent terminal already shows is skipped, since it was probably resumed there without an id. `hc send` types raw text into a shell, but delivers a message to an agent.

## Gotchas

Learned the hard way; each one produced a wrong answer first.

**The slug is the *start* cwd, not the work cwd.** A session that began in the repo root and later moved into a worktree (`claude --worktree` does this) still files under the root's slug, while its transcript records the worktree. Resume from the start cwd; the printed `cd` already walks up to it. Conversely a worktree-slugged session whose directory was since deleted still resumes — from the parent repo.

**CRASHED means "did not exit cleanly".** Reboots, OOM kills and force-closed panes all leave the pid file behind. Within a normal window that is the crash being recovered; widen `--hours` a lot and old force-closed tabs show up too. A session resumed and used after the restart that killed it drops out. Each file records its pid namespace, which changes on every reboot and every container restart, so the next namespace marks when the old one ended. A container restart leaves the kernel's boot time unchanged, so boot time can't mark it. When only the multiplexer died and the machine or container kept running, a later resume is invisible, so check `last:`. Codex keeps no such record; its lost sessions stay under RESUMABLE.

**`--hours` counts from a session's last activity, not from the crash.** Agents idle over a weekend before the machine went down need `--hours 72` or more to show up.

**Codex's app-server daemon rejects permission flags on resume.** A wrapper that routes through it (`codex --remote …`) fails with "Permission overrides are not supported when resuming a remote task". Resume with a plain launch command instead of the one carrying a bypass flag. Inside the herdr app, Codex needs `--no-daemon`, or it runs its commands outside the terminal; that flag fails next to `--remote`, which is why the app's lines use their own command.

**Codex filenames contain dashes in the timestamp.** `rollout-2026-01-07T10-33-48-<uuid>.jsonl` — never `split("-")` for the id. Anchor a UUID regex at the end of the stem. A truncated id silently fails to match the live process, so a running agent looks dead.

**Rank by mention count, not mtime.** Long-running sessions drift across topics; a ticket's real owner is usually the transcript that names it hundreds of times, not the one touched most recently. That is what `find` does.

**Labels lie.** A tab named after one ticket may have opened as a review of a different PR, and a session may have moved on to a successor ticket. Confirm against the opening turn and the branch, and say so when they disagree.

**Not every `ABC-123` is a ticket.** Transcripts quote model names, other teams' tickets, and unrelated PR numbers. A ticket named in the *opening* turn is the subject; one merely frequent may not be.

**Codex and skills inject `role: user` turns.** The AGENTS.md block and skill preambles are not the human talking. Filter them or the "first message" is boilerplate.

**Transcripts reach 100 MB+.** Never read one whole, and never hand one to a subagent to read. The script bounds itself to a head and tail read; use `show` or `find` instead of `cat`.

**Subagent transcripts cannot be resumed.** They nest under the parent session id. Resume the parent, or start fresh in the worktree. A worktree named `agent-<hex>` *is* a subagent's — there is no top-level project dir for it.

**`grep` may be aliased to another implementation** (for example `ugrep`), which parses flags differently and fails on `grep -rl -i`. Use `command grep` in ad-hoc shell — which is why the script counts matches in Python instead.

**Set the launch-command vars in `.zshenv`, not `.zshrc`.** The skill is normally run by an agent through a tool call — a non-interactive shell, which sources `.zshenv` only. Put `AGENT_SESSIONS_CLAUDE_CMD` in `.zshrc` and it is silently ignored, so the printed lines fall back to a bare `claude` / `codex` with no hint why.

**Live agents may carry no id on argv.** `claude --resume` (interactive picker) and `claude --worktree` show no session id in `ps`. Match those on `/proc/<pid>/cwd` instead.
