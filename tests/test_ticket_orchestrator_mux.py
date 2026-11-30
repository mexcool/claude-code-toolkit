import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


MUX = Path(__file__).resolve().parents[1] / "plugins/prompts/skills/ticket-orchestrator/scripts/mux.sh"
THREAD = "proj-123-lead"
WORKTREE = "/repo/worktrees/feature-long-worktree-name"
TRUNCATED_TITLE = f"⠋ {THREAD} | feature-long-worktree-..."
HC = r"""#!/usr/bin/env bash
case "$1" in
  ls) jq -n --argjson terminals "$MUX_TEST_TERMINALS" \
        '{terminals: [$terminals[] | {address, state, agent: .status.app}]}' ;;
  get) jq -en --argjson terminals "$MUX_TEST_TERMINALS" --arg address "$2" \
        '$terminals[] | select(.address == $address)' ;;
  *) exit 64 ;;
esac
"""


class AppLeadTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        hc = Path(directory.name) / "hc"
        hc.write_text(HC)
        hc.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{directory.name}:{os.environ['PATH']}"}

    def lookup(self, *terminals):
        return subprocess.run(
            [MUX, "app-lead", THREAD, WORKTREE],
            env={**self.env, "MUX_TEST_TERMINALS": json.dumps(terminals)},
            capture_output=True,
            text=True,
        )

    def terminal(self, **fields):
        return {
            "address": "t1",
            "state": "live",
            "status": {"app": "codex"},
            "labels": {"herdr.space": "sp1", "herdr.tab": "tb1"},
            "title": TRUNCATED_TITLE,
            **fields,
        }

    def test_truncated_worktree_with_exact_cwd(self):
        for fields in ({"cwd": WORKTREE}, {"foreground": {"cwd": WORKTREE}}):
            with self.subTest(fields=fields):
                result = self.lookup(self.terminal(**fields))
                self.assertEqual((result.returncode, result.stdout), (0, "t1\n"), result.stderr)

    def test_truncated_worktree_without_exact_cwd(self):
        for fields in ({}, {"cwd": f"{WORKTREE}-other", "foreground": {"cwd": "/repo"}}):
            with self.subTest(fields=fields):
                result = self.lookup(self.terminal(**fields))
                self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_exact_cwd_with_unrelated_title(self):
        for title in ("proj-123-impl | feature-long-worktree-...", f"{THREAD} | unrelated-..."):
            with self.subTest(title=title):
                result = self.lookup(self.terminal(cwd=WORKTREE, title=title))
                self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_full_worktree_title_with_different_cwd(self):
        title = f"{THREAD} | {Path(WORKTREE).name}"
        result = self.lookup(self.terminal(cwd="/repo", title=title))
        self.assertEqual((result.returncode, result.stdout), (0, "t1\n"), result.stderr)

    def test_ambiguous_match(self):
        result = self.lookup(self.terminal(cwd=WORKTREE), self.terminal(address="t2", cwd=WORKTREE))
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("multiple Herdr app terminals", result.stderr)


if __name__ == "__main__":
    unittest.main()
