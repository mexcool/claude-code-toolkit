#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer>=0.15", "zstandard"]
# ///
"""
Find, search, and resume Claude Code + Codex agent sessions.

Both CLIs write one JSONL transcript per session. This reads those transcripts,
matches them against live processes, and prints ready-to-paste resume commands.

Transcript layout:
  Claude  ~/.claude/projects/<slugified-start-cwd>/<session-uuid>.jsonl
          subagents nest under <session-uuid>/subagents/agent-<id>.jsonl
  Codex   ~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<session-id>.jsonl
          (.jsonl.zst once Codex compresses it, after about a week)

Claude also writes ~/.claude/sessions/<pid>.json per interactive process and
deletes it on a clean exit, so a file whose pid is gone marks a crashed session.

Big transcripts are common (100 MB+), so metadata comes from a bounded head
read and the last user turn from a bounded tail read. Nothing loads whole.
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import typer
import zstandard

app = typer.Typer(
    add_completion=False,
    help="Find, search, and resume Claude Code + Codex agent sessions.",
    no_args_is_help=False,
)

CLAUDE_ROOT = Path.home() / ".claude" / "projects"
CLAUDE_PIDS = Path.home() / ".claude" / "sessions"
CODEX_INDEX = Path.home() / ".codex" / "session_index.jsonl"  # id -> thread_name
CODEX_ROOTS = [
    Path.home() / ".codex" / "sessions",
    Path.home() / ".codex" / "archived_sessions",
]

# Launch commands used in the printed resume lines. Override when the user drives
# these CLIs through wrapper aliases (extra flags, a different auth env, ...).
CLAUDE_CMD = os.environ.get("AGENT_SESSIONS_CLAUDE_CMD", "claude")
CODEX_CMD = os.environ.get("AGENT_SESSIONS_CODEX_CMD", "codex")
# Inside the herdr app Codex must run its commands in the terminal, not the shared
# daemon, and --no-daemon conflicts with a wrapper that adds --remote.
HC_CODEX_CMD = os.environ.get("AGENT_SESSIONS_HC_CODEX_CMD", "codex --no-daemon")

HEAD_LINES = 4000  # enough to reach cwd + the first real user turn
TAIL_BYTES = 2_000_000  # enough to reach the last user turn
TICKET_RE = re.compile(r"\b[A-Za-z]{2,5}-\d{1,6}\b")
ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
# rollout-<ISO-ts-with-dashes>-<uuid>.jsonl — anchor on the trailing UUID, never split("-")
UUID_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl(\.zst)?$", re.I
)

# Turns the CLIs inject that are not the user talking.
NOISE_PREFIXES = ("<local-command", "<command-", "<task-notification>", "Caveat:")
NOISE_CONTAINS = (
    "local-command-caveat",
    "<environment_context>",
    "AGENTS.md instructions",  # Codex injects this as a role=user turn
    "Base directory for this skill:",  # a skill preamble, not the human ask
)


@dataclass
class Session:
    tool: str  # "claude" | "codex"
    sid: str
    path: Path
    mtime: float
    size: int
    cwd: str | None = None
    branch: str | None = None
    first: str | None = None
    last: str | None = None
    args: str | None = None
    tickets: list[str] = field(default_factory=list)
    pid: int | None = None  # set when a live process holds this session
    crashed: dict | None = None  # its ~/.claude/sessions entry, when the process crashed
    model: str | None = None
    effort: str | None = None  # Codex reasoning effort
    terminal: dict | None = None  # the herdr app terminal it was lost from
    title: str | None = None  # Claude's generated title, which herdr shows as the tab name

    @property
    def resume_cmd(self) -> str:
        cwd = self.cwd or str(Path.home())
        if self.tool == "claude":
            cwd = _start_cwd(cwd, self.path.parent.name)
            model = f" --model {self.model}" if self.model else ""
            cmd = f"{CLAUDE_CMD}{model} --resume {self.sid}"
        else:
            flags = f" -m {self.model}" if self.model else ""
            flags += f" -c model_reasoning_effort={self.effort}" if self.effort else ""
            cmd = f"{HC_CODEX_CMD if self.terminal else CODEX_CMD}{flags} resume {self.sid}"
        if self.terminal:  # type it into the shell the app left in the agent's place
            return f"hc send {self.terminal['address']} {shlex.quote(f'cd {cwd} && {cmd}')}"
        return f"cd {cwd} && \\\n  {cmd}"


def _start_cwd(cwd: str, project_dir: str) -> str:
    """Claude files a session under its *start* cwd, slugified, and resumes only from
    there. A session started in a repo root that moved into a worktree records the
    worktree as its cwd, so walk up to the directory whose slug matches."""
    for p in (Path(cwd), *Path(cwd).parents):
        if re.sub(r"[^A-Za-z0-9]", "-", str(p)) == project_dir:
            return str(p)
    return cwd


def _clean(text: str) -> str:
    return " ".join(text.split())


def _is_noise(text: str) -> bool:
    return text.startswith(NOISE_PREFIXES) or any(n in text[:80] for n in NOISE_CONTAINS)


def _claude_text(rec: dict) -> str:
    msg = rec.get("message")
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, list):
        return "".join(
            c.get("text", "")
            for c in content
            if isinstance(c, dict) and c.get("type") == "text"
        )
    return content if isinstance(content, str) else ""


def _codex_text(rec: dict) -> str:
    payload = rec.get("payload") or {}
    if payload.get("role") != "user":
        return ""
    content = payload.get("content")
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content if isinstance(content, str) else ""


def _iter_json(lines) -> object:
    for line in lines:
        try:
            yield json.loads(line)
        except Exception:
            continue


def _open(path: Path) -> io.TextIOBase:
    if path.suffix == ".zst":
        raw = zstandard.ZstdDecompressor().stream_reader(path.open("rb"))
        return io.TextIOWrapper(raw, errors="ignore")
    return path.open(errors="ignore")


def _head(path: Path, limit: int = HEAD_LINES) -> list[str]:
    out = []
    with _open(path) as fh:
        for i, line in enumerate(fh):
            if i >= limit:
                break
            out.append(line)
    return out


def _tail(path: Path, nbytes: int = TAIL_BYTES) -> list[str]:
    if path.suffix == ".zst":  # no seeking in a compressed stream
        with _open(path) as fh:
            return fh.read()[-nbytes:].splitlines()[1:]
    size = path.stat().st_size
    with path.open("rb") as fh:
        fh.seek(max(0, size - nbytes))
        blob = fh.read()
    return blob.decode("utf-8", "ignore").splitlines()[1:]


def _parse(sess: Session) -> Session:
    text_of = _claude_text if sess.tool == "claude" else _codex_text
    tickets: dict[str, int] = {}

    for rec in _iter_json(_head(sess.path)):
        if sess.tool == "claude":
            sess.cwd = sess.cwd or rec.get("cwd")
            sess.branch = sess.branch or rec.get("gitBranch")
            if rec.get("type") != "user":
                continue
        else:
            payload = rec.get("payload") or {}
            sess.cwd = sess.cwd or payload.get("cwd")
        raw = text_of(rec)
        if not raw:
            continue
        text = _clean(raw)
        if m := ARGS_RE.search(raw):
            sess.args = sess.args or _clean(m.group(1))[:140] or None
        if _is_noise(text):  # skill preambles are full of example ids
            continue
        for t in TICKET_RE.findall(text):
            tickets[t] = tickets.get(t, 0) + 1
        if sess.first is None and text:
            sess.first = text[:240]

    for rec in _iter_json(_tail(sess.path)):
        if rec.get("type") == "ai-title":
            sess.title = rec.get("aiTitle") or sess.title
        if rec.get("type") == "assistant":  # Claude
            model = (rec.get("message") or {}).get("model") or ""
            sess.model = model if model.startswith("claude-") else sess.model
        if rec.get("type") == "turn_context":  # Codex
            ctx = rec.get("payload") or {}
            sess.model, sess.effort = ctx.get("model", sess.model), ctx.get("effort", sess.effort)
        if sess.tool == "claude" and rec.get("type") != "user":
            continue
        text = _clean(text_of(rec))
        if text and not _is_noise(text):
            sess.last = text[:240]

    sess.tickets = sorted(tickets, key=tickets.get, reverse=True)[:4]
    return sess


def _discover(hours: float) -> list[Session]:
    cutoff = time.time() - hours * 3600
    found: list[Session] = []

    for path in CLAUDE_ROOT.glob("*/*.jsonl"):  # one level = top-level sessions only
        st = path.stat()
        if st.st_mtime >= cutoff:
            found.append(
                Session("claude", path.stem, path, st.st_mtime, st.st_size)
            )

    codex: dict[str, Session] = {}
    for root in CODEX_ROOTS:
        for path in sorted(root.rglob("rollout-*.jsonl*"), key=lambda p: p.suffix != ".zst"):
            st = path.stat()
            if st.st_mtime >= cutoff and (m := UUID_RE.search(path.name)):
                codex[m.group(1)] = Session("codex", m.group(1), path, st.st_mtime, st.st_size)
    found += codex.values()

    return sorted(found, key=lambda s: s.mtime, reverse=True)


def _live() -> dict[str, dict]:
    """Map session-id -> {pid, cwd, tool}. Keyed '' for agents with no id on argv."""
    out: dict[str, dict] = {}
    try:
        ps = subprocess.run(
            ["ps", "-eo", "pid=,args="], capture_output=True, text=True, timeout=10
        ).stdout
    except Exception:
        return out
    for line in ps.splitlines():
        line = line.strip()
        if not line:
            continue
        pid_str, _, args = line.partition(" ")
        argv = args.split()
        if not argv:
            continue
        exe = Path(argv[0]).name
        if exe not in ("claude", "codex"):
            continue
        if "app-server" in args or "--serve" in args or "mcp-server" in args:
            continue
        sid = ""
        for i, tok in enumerate(argv):
            if tok in ("--resume", "resume") and i + 1 < len(argv):
                nxt = argv[i + 1]
                if not nxt.startswith("-"):
                    sid = nxt
                break
        pid = int(pid_str)
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = None
        out.setdefault(sid, {"pid": pid, "cwd": cwd, "tool": exe})
    return out


def _pid_alive(pid: int, proc_start: str | None) -> bool:
    """Is pid still the process that wrote its session file? Pids get reused, so on
    Linux compare /proc start time with the file's `procStart`."""
    if not Path("/proc/self").exists():  # macOS: existence is the best we get
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except OSError:
        return False
    return not proc_start or fields[19] == proc_start  # field 22: starttime


def _run_start() -> float | None:
    """When the current pid namespace began: its pid 1's start, which is the boot on
    a plain machine and the container's start in a container."""
    try:
        ticks = int(Path("/proc/1/stat").read_text().rsplit(")", 1)[1].split()[19])
        stat = Path("/proc/stat").read_text()
        btime = float(re.search(r"^btime (\d+)", stat, re.MULTILINE).group(1))
    except (OSError, AttributeError, ValueError, IndexError):
        return None
    return btime + ticks / os.sysconf("SC_CLK_TCK")


def _crashed() -> dict[str, dict]:
    """Session id -> its newest ~/.claude/sessions entry, when that process is gone.

    `pidDomain` names the pid namespace a process ran in, and a new one starts on
    every reboot and every container restart. `died_by` is when the run after the
    process's own began: a session written to after that was resumed since, and is
    no longer lost."""
    infos = []
    for f in CLAUDE_PIDS.glob("*.json"):
        try:
            info = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(info, dict) and {"sessionId", "startedAt", "pid"} <= info.keys():
            infos.append(info)

    starts: dict[str, float] = {}  # pid namespace -> its first agent's start
    for i in infos:
        if dom := i.get("pidDomain"):
            starts[dom] = min(starts.get(dom, i["startedAt"]), i["startedAt"])
    runs = sorted(t / 1000 for t in starts.values())
    if now := _run_start():  # the current run, which may have no agent yet
        runs = sorted([*runs, now])

    newest = {i["sessionId"]: i for i in sorted(infos, key=lambda i: i["startedAt"])}
    out = {}
    for sid, info in newest.items():
        if _pid_alive(int(info["pid"]), info.get("procStart")):
            continue
        own = starts.get(info.get("pidDomain"))
        info["died_by"] = next((r for r in runs if own and r > own / 1000), None)
        out[sid] = info
    return out


def _herdr() -> list[dict]:
    try:
        raw = subprocess.run(
            ["herdr", "agent", "list"], capture_output=True, text=True, timeout=10
        ).stdout
        return json.loads(raw)["result"]["agents"]
    except Exception:
        return []


def _hc() -> list[dict]:
    """Terminals in the herdr app's core, which `hc ls` prints as JSON when piped."""
    try:
        raw = subprocess.run(["hc", "ls"], capture_output=True, text=True, timeout=10).stdout
        return json.loads(raw)["terminals"]
    except Exception:
        return []


def _hc_shells(terminals: list[dict]) -> list[dict]:
    """Terminals running a bare shell, with the names they can be matched by. After a
    restart the app brings each terminal back in the agent's last folder, with a shell
    where an agent was that never reported a resume command."""
    shells = ("zsh", "bash", "sh", "fish")
    out = []
    for t in terminals:
        if t.get("agent") not in shells:
            continue
        try:
            raw = subprocess.run(["hc", "get", t["address"]], capture_output=True, text=True, timeout=10)
            info = json.loads(raw.stdout)
            # hc ls still says zsh when a Codex picker is reading the keystrokes.
            if info["foreground"]["name"] not in shells or info.get("status"):
                continue
            labels = info.get("labels") or {}
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            continue  # no confirmed foreground shell
        tab = (t.get("where") or "").rpartition(" / ")[2]
        out.append(t | {"names": {t.get("name"), labels.get("mux.name"), tab} - {None, ""}})
    return out


def _codex_names() -> dict[str, str]:
    names = {}
    for rec in _iter_json(CODEX_INDEX.read_text().splitlines() if CODEX_INDEX.exists() else []):
        if isinstance(rec, dict) and rec.get("thread_name"):
            names[rec["id"]] = rec["thread_name"]
    return names


def _count(path: Path, needle: str) -> int:
    """Stream-count occurrences. Deliberately not shelling out to grep."""
    n, tail = 0, ""
    with _open(path) as fh:
        while chunk := fh.read(1 << 20):
            blob = tail + chunk
            n += blob.count(needle)
            tail = blob[-len(needle) :] if len(needle) > 1 else ""
    return n


def _age(mtime: float) -> str:
    mins = (time.time() - mtime) / 60
    if mins < 90:
        return f"{mins:.0f}m ago"
    if mins < 60 * 36:
        return f"{mins / 60:.0f}h ago"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))


def _subject(text: str) -> str | None:
    """The ticket or PR an invocation line is about, if it names one."""
    if not text:
        return None
    if m := TICKET_RE.search(text):  # ABC-123, bare or inside a tracker URL
        return m.group(0).upper()
    if m := re.search(r"/pull/(\d+)", text):  # a full PR URL
        return f"PR {m.group(1)}"
    if m := re.fullmatch(r"#?(\d{2,6})", text.strip()):  # the whole arg is a number
        return f"PR {m.group(1)}"
    return None


def _label(s: Session) -> str:
    """What the session is about. The opening invocation beats a ticket tally —
    transcripts quote unrelated ids (model names, other teams' tickets) freely.
    Prefer the id inside that invocation over its raw text, so a pasted URL reads
    as PROJ-123 rather than a truncated link."""
    for text in (s.args, s.first):
        if subject := _subject(text or ""):
            return subject
    if s.tickets:
        return s.tickets[0].upper()
    return (s.args or s.first or "?")[:44]


@app.command("list")
def list_sessions(
    hours: float = typer.Option(24, "--hours", "-h", help="Look-back window."),
    repo: str = typer.Option(None, "--repo", help="Substring filter on session cwd."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Recent sessions, split into live (reattach) and dead (resume)."""
    live = _live()
    sessions = [_parse(s) for s in _discover(hours)]
    if repo:
        sessions = [s for s in sessions if s.cwd and repo in s.cwd]

    for s in sessions:
        if hit := live.get(s.sid):
            s.pid = hit["pid"]
    # Agents launched without an id on argv (picker, --worktree): match on cwd.
    if anon := live.get(""):
        for s in sessions:
            if s.pid is None and s.cwd and anon.get("cwd") == s.cwd:
                s.pid = anon["pid"]
                break

    stale = _crashed()
    for s in sessions:
        info = stale.get(s.sid)
        if s.pid or not info:
            continue
        if info["died_by"] and s.mtime > info["died_by"]:  # resumed in a later run
            continue
        s.crashed = info

    # In the herdr app, put each lost agent back in the terminal it was lost from. A
    # Codex agent counts as lost when a shell's name matches its thread name and it was
    # last active before this run began, since Codex leaves no crash record.
    terminals = _hc()
    shells = _hc_shells(terminals)
    codex_names = _codex_names() if shells else {}
    running = {(t.get("where") or "").rpartition(" / ")[2] for t in terminals if t.get("status")}
    run_start = _run_start()
    for s in sorted(sessions, key=lambda s: s.tool != "claude"):
        if s.pid or not shells or (s.tool == "claude" and not s.crashed):
            continue
        name = (s.crashed or {}).get("name") or codex_names.get(s.sid)
        if s.tool == "codex" and (name in running or not (run_start and s.mtime < run_start)):
            continue  # resumed there without an id, or quit since the restart
        here = [t for t in shells if t.get("cwd") in {s.cwd, (s.crashed or {}).get("cwd")}]
        named = [t for t in here if t["names"] & {name, s.title}]
        if pick := named[:1]:
            s.terminal = pick[0]
            s.crashed = s.crashed or {"name": name}
            shells.remove(pick[0])

    if as_json:
        typer.echo(
            json.dumps(
                [
                    {
                        "tool": s.tool,
                        "session": s.sid,
                        "cwd": s.cwd,
                        "branch": s.branch,
                        "tickets": s.tickets,
                        "pid": s.pid,
                        "crashed": bool(s.crashed),
                        "terminal": (s.terminal or {}).get("address"),
                        "mtime": s.mtime,
                        "resume": s.resume_cmd.replace("\\\n ", ""),
                    }
                    for s in sessions
                ],
                indent=2,
            )
        )
        return

    agents = _herdr()
    if agents:
        typer.echo("LIVE under herdr — reattach with `herdr`, do NOT resume:\n")
        for a in agents:
            typer.echo(
                f"  {a['agent']:<7} {a['agent_status']:<8} {a['tab_id']:<22} "
                f"{a['terminal_title_stripped']}"
            )
        typer.echo("")

    app_agents = [t for t in terminals if t.get("status")]  # only agents report a status
    if app_agents:
        typer.echo("LIVE in the herdr app — reattach there, do NOT resume:\n")
        for t in app_agents:
            typer.echo(
                f"  {t['agent']:<12} {t.get('status') or '-':<8} {t['address']:<6} "
                f"{t.get('where') or t.get('cwd')}"
            )
        typer.echo("")

    alive = [s for s in sessions if s.pid]
    crashed = [s for s in sessions if s.crashed]
    dead = [s for s in sessions if not s.pid and not s.crashed]

    if alive:
        typer.echo(f"RUNNING ({len(alive)}) — process still up, reattach:\n")
        for s in alive:
            typer.echo(
                f"  [{s.tool}] {_label(s)}  pid {s.pid}  {_age(s.mtime)}\n"
                f"    {s.sid}  ·  {s.cwd}"
            )
        typer.echo("")

    if crashed:
        typer.echo(
            f"CRASHED ({len(crashed)}) — open when their process died, resume these:\n"
        )
        for s in crashed:
            _print_resumable(s)

    typer.echo(f"RESUMABLE ({len(dead)}) — last {hours:g}h, newest first:\n")
    for s in dead:
        _print_resumable(s)


def _print_resumable(s: Session) -> None:
    branch = f" [{s.branch}]" if s.branch else ""
    name = (s.crashed or {}).get("name")  # the session's name, often its tab's
    named = f"{name} · " if name else ""
    typer.echo(f"  # {named}{_label(s)}{branch} · {_age(s.mtime)} · {s.size / 1e6:.1f} MB")
    if s.last:
        typer.echo(f"  # last: {s.last[:110]}")
    if s.terminal:
        typer.echo(f"  # herdr app: lost from {s.terminal['address']} ({s.terminal.get('where')})")
    typer.echo(f"  {s.resume_cmd}\n")


@app.command("find")
def find(
    pattern: str = typer.Argument(..., help="Ticket id, PR number, or any string."),
    hours: float = typer.Option(720, "--hours", "-h", help="Look-back window."),
    top: int = typer.Option(8, "--top", help="How many hits to show."),
) -> None:
    """Rank transcripts by how often PATTERN appears. Mention count beats mtime."""
    scored = []
    for s in _discover(hours):
        if n := _count(s.path, pattern):
            scored.append((n, s))
    scored.sort(key=lambda x: x[0], reverse=True)

    if not scored:
        typer.echo(f"No transcript mentions {pattern!r} in the last {hours:g}h.")
        raise typer.Exit(1)

    for n, s in scored[:top]:
        _parse(s)
        typer.echo(
            f"{n:>6}x  [{s.tool}] {s.sid}  {_age(s.mtime)}  {s.size / 1e6:.1f} MB\n"
            f"        cwd: {s.cwd}\n"
            f"        {(s.first or '')[:120]}\n"
            f"  {s.resume_cmd}\n"
        )


@app.command("show")
def show(
    session: str = typer.Argument(..., help="Session id or a unique prefix."),
    limit: int = typer.Option(0, "--limit", "-n", help="Only the last N turns."),
    hours: float = typer.Option(720, "--hours", "-h", help="Look-back window."),
) -> None:
    """Print the human turns of one session — the fast way to read a transcript."""
    matches = [s for s in _discover(hours) if s.sid.startswith(session)]
    if not matches:
        typer.echo(f"No session starts with {session!r} in the last {hours:g}h.")
        raise typer.Exit(1)
    s = _parse(matches[0])
    text_of = _claude_text if s.tool == "claude" else _codex_text

    turns = []
    with _open(s.path) as fh:
        for rec in _iter_json(fh):
            if s.tool == "claude" and rec.get("type") != "user":
                continue
            text = _clean(text_of(rec))
            if text and not _is_noise(text):
                turns.append(text)

    typer.echo(f"# [{s.tool}] {s.sid}\n# cwd: {s.cwd}\n# turns: {len(turns)}\n")
    for t in turns[-limit:] if limit else turns:
        typer.echo(f"- {t}\n")


@app.callback(invoke_without_command=True)
def default(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        ctx.invoke(list_sessions)


if __name__ == "__main__":
    app()
