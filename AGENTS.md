# Agent guidance

This file guides any coding agent working in this repository. It is read as `AGENTS.md` by Codex and as `CLAUDE.md` by Claude Code (same file — `CLAUDE.md` is a symlink).

## Public Repository

This is a **public open-source repo**. All content is visible to anyone. Follow these practices:
- Never commit secrets, API keys, tokens, or credentials
- Use generic examples (e.g., `PROJ-123`) — no internal project names, team prefixes, or real ticket IDs
- No internal URLs, Slack channels, employee names, or company-specific references
- No personal shell aliases or machine paths — a skill must run for a stranger. Make the launch command configurable (env var or flag) with a stock default, rather than hardcoding a wrapper alias
- Review diffs before committing for accidental leaks

> **Agents: this bites hardest when a skill is distilled from real work.** The session you learned the lesson in is full of real ticket IDs, PR numbers, repo names, and hostnames, and they get copied across verbatim as "examples". Before committing, scrub the diff:
>
> ```bash
> git diff --cached | grep -niE '<your-org>|<your-ticket-prefix>-[0-9]|<your-domain>|/Users/|/home/[a-z]'
> ```
>
> Rewrite each hit as a placeholder — `PROJ-123`, `myrepo`, `~/…`. Keep the *lesson*, drop the *instance*.

## Project Overview

This is a Claude Code plugin marketplace containing reusable plugins for enhanced development workflows. Plugins provide skills, hooks, commands, and agents that extend Claude Code's functionality.

The plugins are authored for Claude Code, but the **agent-agnostic skills** (see the install list below) are also consumable by **Codex**, which reads skills from `$CODEX_HOME/skills`. `install-codex.sh` symlinks those skills there — one source of skill files, two agents, no copies. See [Installation](#installation).

This repo has no ticket tracker. Commit and PR titles use conventional-commit style (`feat(pr-review): …`, `chore(prompts): …`), not ticket IDs — skip the ticket steps of any global git workflow.

## Verifying changes

There is no CI. Before each commit, run the `verify` skill: [`.claude/skills/verify/SKILL.md`](.claude/skills/verify/SKILL.md), which Codex finds through the link in `.agents/skills`. It is for work on this repo, so it is not in a plugin and `install-codex.sh` does not export it. When a change needs a check the skill lacks, add it there.

## Merging PRs

Merge as the owner's noreply address, `mexcool@users.noreply.github.com`, for both author and committer. GitHub's merge button and `gh pr merge` can't: they accept only the account's registered emails (`--author-email` with the noreply address fails with "Invalid email address"), and by default they author the squash with a personal address, as #11 and #13 were, which this public repo then shows. So merge from git:

1. On the PR branch at its reviewed head, check that it contains `origin/main`: `git fetch origin main && git merge-base --is-ancestor origin/main HEAD`. If it does not, merge `origin/main` into the branch, push it, and use that as the reviewed head; if it does not merge cleanly, get the resolution reviewed first. Otherwise the squash below would undo the newer commits on `main`.
2. Squash the branch into one commit on top of `origin/main`, with the subject `<PR title> (#N)`: `git reset --soft origin/main && git commit`. Check that `git diff <reviewed head> HEAD` is empty. The owner's git config uses the noreply address and signs the commit; the ruleset rejects unsigned ones.
3. Replace the PR branch with it: `git push --force-with-lease=<branch>:<reviewed head> origin HEAD:<branch>`. The lease refuses the push if anything landed on the branch after the review. Never use plain `--force`.
4. Fast-forward `main` to that commit: `git push origin HEAD:main`. The owner bypasses the review rule, as with `gh pr merge --admin`. GitHub marks the PR merged and deletes the branch. If the push is refused as non-fast-forward, `main` moved: start again at step 1.

## Repository Structure

```
.claude-plugin/marketplace.json    # Marketplace manifest listing available plugins
install-codex.sh                   # Symlinks agent-agnostic skills into Codex ($CODEX_HOME/skills)
docs/                              # Explainer pages for people, served by GitHub Pages from main
plugins/
└── <plugin-name>/
    ├── .claude-plugin/plugin.json # Plugin manifest (name, version, hooks reference)
    ├── hooks/hooks.json           # Hook definitions for plugin events
    ├── skills/                    # Skill definitions (SKILL.md files)
    ├── commands/                  # Command definitions (.md files)
    └── agents/                    # Agent definitions (.md files)
```

## Current Plugins

### claude-dev-tools

Plan usage and follow-up checks:

- **claude-limits**: Shows real Claude plan usage limits (session/weekly/per-model/monthly extra-usage) by reading the local OAuth token and calling the `/api/oauth/usage` endpoint. Reports actual plan-limit percentages, not log-based estimates. Subscription auth only — not applicable under Bedrock or a raw API key.

- **follow-up-check**: Schedules a check on shipped work that needs data that does not exist yet. A Linear comment posted now points at a secret gist holding the check plan, scripts and baselines; a native Linear `issueReminder` pings the user on the due date (optionally also in Slack). An optional one-shot cloud routine (`/schedule`) re-posts the comment on the due date for people following the issue. `scripts/follow-up.py` prints a weekday due time with a transcript-expiry warning (`due`) and the session facts to resume (`session`, from `CLAUDE_CODE_SESSION_ID`). Kept with the Claude-specific tools because it relies on Claude Code sessions and routines.

### agent-sessions

Agent-agnostic (exported to Codex):

- **agent-sessions**: Finds, searches, and resumes Claude Code and Codex sessions after a terminal or multiplexer dies. Reads the on-disk JSONL transcripts, matches them against live processes, and prints copy-paste `cd … && <cli> --resume …` commands. Subcommands: `list` (live vs crashed vs resumable), `find <pattern>` (rank transcripts by mention count), `show <id>` (read a transcript's human turns).

  Scans both `~/.claude/projects` and `~/.codex/sessions` on every run, whichever agent invokes it — a dead terminal loses both at once. Crashed Claude sessions come from the `~/.claude/sessions/<pid>.json` files Claude leaves behind when a process dies without a clean exit; Codex keeps no equivalent. Under the herdr app, CRASHED also names the terminal each lost agent belongs to, Codex ones included, and prints the `hc send` line that resumes it there. Launch commands in the printed lines default to stock `claude` / `codex`; override with `AGENT_SESSIONS_CLAUDE_CMD` / `AGENT_SESSIONS_CODEX_CMD` for wrapper aliases.

### prompts

Reusable starter prompts as skills — encode the boilerplate you'd otherwise paste at the start of every session:

- **`/pr-review <PR>`**: Principal-engineer PR review with cross-repo, cross-PR context. Skips nitpicks; flags over-engineering in both the PR and proposed fixes.
- **`/ticket-kickoff <ID>`**: Gather full context on a ticket (parent/related/blocked-by, multi-repo code, recent PRs) and summarize before writing any code.
- **`/kickoff-review <ID>`**: Second-agent review of a pasted kickoff before implementation — simplicity and scope creep, what must land first, checked against the ticket and the latest `origin/main`. Review only; sets expectations for the reply and PR rounds.
- **ticket-orchestrator**: Lead role for one ticket run by two workers in herdr, Rex or herdr-app (herdr-core) panes: an implementer in the lead’s CLI (ticket kickoff, code, PR) and a reviewer in the other CLI (kickoff review, PR review), all in one worktree and one tab. By default two more reviewers join the PR stage, neither with the plan: a second reviewer on Codex Sol in either run, whose first round is blind (the ticket and the PR only), and a consequences reviewer on Claude Sonnet, which reports once who is worse off by each behaviour the PR changes. The lead may skip both at kickoff agreement for a docs-only or tests-only change. Handoffs are files in `~/ticket-orchestrator/<TICKET>/`; the lead sends each message with `scripts/mux.sh prompt`. Claude leads receive background-task notifications. Codex leads run `scripts/codex-wait.sh`, which records each wait result and queues a new turn on completion. Codex parents use it to watch the group inbox. Both check the handoff file and allow a settled worker a 2-minute grace window. `mux.sh` holds every pane and agent call: herdr when `HERDR_ENV=1`, where the state is detected from the screen, else Rex when `REX_SESSION` is set, else the herdr app (herdr-core, `hc`) when `HC_TERMINAL_ID` is set, where the agent reports its own state (OSC 7501) and under Rex `scripts/agent.lua` (run with `rex do`) waits on those reports as events, so even a turn shorter than a poll is seen. Setup refuses to run outside a dedicated worktree, and claims the ticket (assigned to the user, In Progress). The lead sorts findings (must-fix / should-fix / user call / drop) to stop scope growth. A user call is a real cost whose fix is outside the contract or that the plan accepted, also when a review itself called it an accepted limit: only the user accepts a cost. The implementer opens the PR as a draft, and it is marked ready for review after the user has answered each open user call, with the accepted costs listed in the PR description. The lead never drops a finding only because it contradicts the ticket, the contract or an earlier decision, and gives steps that need the user (merge, apply, test page) to the implementer only after the user says yes, with stop conditions. `briefs.md` holds the worker brief templates. Every new Codex parent, lead and worker uses the launch command in `ORCH_CODEX_CMD` when set. Claude leads and workers use `ORCH_CLAUDE_CMD` when set. Create a new Codex lead’s Git worktree before launch. The invoking chat leads a single ticket with its current model, and says so once when that is not the default. Start a separate lead for an explicit handoff or when the user asks to supervise ticket leads. Fable and Astra are the defaults for new Claude and Codex leads. A Claude lead uses Opus for implementation and Sol for both code reviewers. A Codex lead uses Sol for implementation, Opus for the primary reviewer and Sol for the blind reviewer. A meta-orchestrator starts a lead in a separate worktree per ticket. `scripts/latest-codex-model.sh` resolves Astra and Sol from the current CLI catalog. Sonnet handles consequences in either run. A lead started by a parent (a session that runs several loops) reports to it one line per event and sends each step that needs the user to it; `parent.md` is the parent's side (group folder, brief, starting leads, triage, the checks before a merge question) and lists the existing tools next to the small `scripts/` it adds: `inbox-watch.sh`, `wait-until.sh`, `wait-runs.sh`, `wait-scheduled-run.sh`, `ticket-edit.py`. `docs/ticket-orchestrator.html` explains a run to people; when the loop changes, update the page and the plugin version in its footer.
- **`/altitude`, `/deeper`, `/range`**: Ask for more without growing the change. `/altitude` steps back to the outcome, the problem's assumptions and the rules any solution must meet. `/deeper` works from raw evidence with real instruments and proves the result with a check other than the model's judgement. `/range` borrows the standard checks of the other fields the work touches. User-invoked only: `disable-model-invocation` for Claude Code, `agents/openai.yaml` for Codex. `docs/be-more-ambitious.html` is the reference page for people; when one of the three skills changes, update the page.

### reference-docs

Agent-agnostic (exported to Codex). Reference books/docs published for LLM consumption (llms.txt style), each as a skill that embeds the text's section map and fetches only the sections relevant to the conversation — never the full text:

- **inference-engineering**: Grounds model-serving and inference-optimization answers in *Inference Engineering* (Philip Kiely, Baseten Books, 2026). Covers inference engines, quantization, speculative decoding, caching, GPU hardware, modality-specific serving, and production infra. Fetches per-section markdown from `baseten.co/inference-engineering/book/…` on demand.

To add another book: check it publishes stable per-section URLs (an `llms.txt` index is the tell), then add a sibling skill whose SKILL.md holds the section map and fetch instructions.

### cli-dev

Agent-agnostic (exported to Codex). Skills for designing and reviewing CLIs that coding agents drive via shell execution:

- **axi**: Agent eXperience Interface — ergonomic standards for agent-facing CLI tools. Use when building, modifying, or reviewing any CLI an agent will call.
- **cursor-cli-dev**: Designs or reviews CLIs for reliable non-interactive use: flags over prompts, layered `--help` with examples, stdin/pipelines, fast actionable errors, idempotency, dry-run.

### gist

Agent-agnostic (exported to Codex):

- **gist**: Conventions for GitHub Gists as an internal pastebin via the `gh` CLI — creating, sharing, reading, and piping gist content into other tools.

### obsidian-helper

- **`/done` command**: Summarizes the current session and saves it as a note in the Obsidian work vault.

### pastila

Encrypted pastebin sharing via [pastila.nl](https://pastila.nl/) (ClickHouse's encrypted pastebin):

- **`/pastila` command**: Upload text, files, or conversation context to get shareable end-to-end encrypted URLs. Also supports decrypting existing pastila URLs. Uses AES-GCM encryption matching the web interface.

### ponytail (third-party, referenced)

Not authored here — referenced via a `github` source in `marketplace.json` pinned to `v4.5.0` (sha `60a75f8`); no code is vendored. Bump the `ref`/`sha` to update. Lazy senior-dev mode (YAGNI, stdlib first). Credit + commands: [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail).

## Plugin Development

When adding a new skill to an existing plugin:

1. Create `plugins/<name>/skills/<skill-name>/SKILL.md`
2. Bump `version` in `plugins/<name>/.claude-plugin/plugin.json` so the plugin system re-caches
3. Document the skill in this file under the plugin's section
4. Run `/reload-plugins` (or `/plugin` to update)

When adding a rule to an existing skill (most often a checklist such as `pr-review`), keep the list from growing forever. Add a line only when all three are true:

1. A real run of the skill missed something.
2. The current wording should have caught it and did not.
3. The new line has no domain words: it names the kind of mistake, not the case.

Merge the new line into an existing bullet, and remove a line if you can. Keep each skill to about one screen. "Check each input's unit and bound" passes this test; "count unpriced rows per key" does not.

When adding a new plugin:

1. Create directory structure under `plugins/<name>/`
2. Create `.claude-plugin/plugin.json` with manifest
3. Add entry to `.claude-plugin/marketplace.json`
4. Hooks use `${CLAUDE_PLUGIN_ROOT}` variable for relative paths within the plugin
5. If the plugin's skills are agent-agnostic (no Claude-only features — hooks, `/compact`, Agent Teams, the usage endpoint), add its name to `AGENT_AGNOSTIC_PLUGINS` in `install-codex.sh` so Codex gets them too. Keep skills self-contained: a portable skill must not depend on `${CLAUDE_PLUGIN_ROOT}` or Claude-only tools.

Hook matchers in `hooks.json`:
- `"*"` matches all tools
- `"-"` matches PreToolUse only (before any tool runs)
- `"Edit|Write"` uses pipe for OR matching specific tools

## Installation

### Claude Code (plugin marketplace)

```bash
# Add marketplace to Claude Code
/plugin marketplace add https://github.com/mexcool/claude-code-toolkit

# Install a plugin
/plugin install claude-dev-tools@claude-code-toolkit
```

### Codex (agent-agnostic skills)

This toolkit installs Codex skills in `$CODEX_HOME/skills` (default `~/.codex/skills`). Symlink the agent-agnostic skills there:

```bash
./install-codex.sh   # idempotent; re-run after pulling new skills
```

Installs `agent-sessions`, `altitude`, `axi`, `cursor-cli-dev`, `deeper`, `gist`, `inference-engineering`, `kickoff-review`, `pr-review`, `range`, `ticket-kickoff`, `ticket-orchestrator`. `claude-dev-tools` is Claude-specific (usage endpoint, Claude Code sessions, routines and background tasks) and intentionally not exported; `obsidian-helper` / `pastila` are slash-commands, not skills.
