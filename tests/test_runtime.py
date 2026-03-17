from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from loki_runtime.runtime import (
    LokiError,
    RunOptions,
    build_claude_command,
    build_codex_command,
    check_prereqs,
    execute_run,
    normalize_prompt_dirs,
    parse_template_vars,
    render_template,
)


def write_script(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class LokiRuntimeTest(unittest.TestCase):
    def test_parse_template_vars(self) -> None:
        self.assertEqual(parse_template_vars(["A=1", "B=two=three"]), {"A": "1", "B": "two=three"})

    def test_render_template_uses_shared_prompt_set(self) -> None:
        prompt_dirs = normalize_prompt_dirs(prompt_set="shared-test-port")
        text = render_template("test_port_iteration.md", prompt_dirs, {"FAILURE_SUMMARY": "boom"})
        self.assertIn("boom", text)

    def test_missing_template_raises(self) -> None:
        with self.assertRaises(LokiError):
            render_template("missing.md", [], {})

    def test_build_codex_command(self) -> None:
        input_dir = str(Path("/tmp/input").resolve())
        cmd = build_codex_command(
            workspace_dir=Path("/tmp/work"),
            input_diagram_path=Path("/tmp/input/diagram.puml"),
            extra_dirs=[Path("/tmp/original")],
            output_last_message=Path("/tmp/out.txt"),
        )
        self.assertEqual(
            cmd,
            [
                "codex",
                "exec",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "--cd",
                "/tmp/work",
                "--add-dir",
                input_dir,
                "--add-dir",
                "/tmp/original",
                "--json",
                "--output-last-message",
                "/tmp/out.txt",
                "-",
            ],
        )

    def test_build_claude_command(self) -> None:
        self.assertEqual(build_claude_command(), ["claude", "--dangerously-skip-permissions", "--print"])

    def test_codex_run_writes_event_and_last_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            write_script(
                fake_bin / "codex",
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == "login" && "${2:-}" == "status" ]]; then
  exit 0
fi
if [[ "${1:-}" == "exec" ]]; then
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --output-last-message)
        printf 'last-message\\n' > "$2"
        shift 2
        ;;
      --add-dir|--cd)
        shift 2
        ;;
      *)
        shift
        ;;
    esac
  done
  printf '%s\\n' '{"type":"response.output_text","text":"ok"}'
  exit 0
fi
exit 1
""",
            )
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["CODEX_HOME"] = str(root / "codex-home")
            (root / "codex-home" / "sessions").mkdir(parents=True)
            original_path = os.environ.get("PATH")
            original_codex_home = os.environ.get("CODEX_HOME")
            os.environ.update(env)
            try:
                prompt_dir = root / "prompts"
                prompt_dir.mkdir()
                (prompt_dir / "prompt.md").write_text("hello", encoding="utf-8")
                options = RunOptions(
                    provider="codex",
                    workspace_dir=root,
                    input_diagram_path=root / "diagram.puml",
                    events_log=root / "events.jsonl",
                    stderr_log=root / "stderr.log",
                    output_last_message=root / "last.txt",
                    event_type="test-port.adapter",
                    phase="test-port-initial",
                    iteration="0",
                    prompt_template="prompt.md",
                    prompt_dirs=[prompt_dir],
                    template_vars={},
                    extra_dirs=[root / "original"],
                )
                rc = execute_run(options)
                self.assertEqual(rc, 0)
                lines = (root / "events.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(lines[0])["phase"], "test-port-initial")
                self.assertEqual(json.loads(lines[1])["text"], "ok")
                self.assertEqual((root / "last.txt").read_text(encoding="utf-8"), "last-message\n")
            finally:
                if original_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = original_path
                if original_codex_home is None:
                    os.environ.pop("CODEX_HOME", None)
                else:
                    os.environ["CODEX_HOME"] = original_codex_home

    def test_claude_run_writes_event_and_last_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            write_script(
                fake_bin / "claude",
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == "--version" ]]; then
  printf 'claude-test\\n'
  exit 0
fi
printf 'message from claude\\n'
""",
            )
            original_path = os.environ.get("PATH")
            os.environ["PATH"] = f"{fake_bin}:{original_path}"
            try:
                prompt_dir = root / "prompts"
                prompt_dir.mkdir()
                (prompt_dir / "prompt.md").write_text("hello", encoding="utf-8")
                options = RunOptions(
                    provider="claude",
                    workspace_dir=root,
                    input_diagram_path=root / "diagram.puml",
                    events_log=root / "events.jsonl",
                    stderr_log=root / "stderr.log",
                    output_last_message=root / "last.txt",
                    event_type="andvari.adapter",
                    phase="declare",
                    iteration="0",
                    prompt_template="prompt.md",
                    prompt_dirs=[prompt_dir],
                    template_vars={},
                    extra_dirs=[],
                )
                rc = execute_run(options)
                self.assertEqual(rc, 0)
                self.assertEqual(len((root / "events.jsonl").read_text(encoding="utf-8").splitlines()), 1)
                self.assertEqual((root / "last.txt").read_text(encoding="utf-8"), "message from claude\n")
            finally:
                if original_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = original_path

    def test_check_prereqs_rejects_unwritable_codex_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            write_script(
                fake_bin / "codex",
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == "login" && "${2:-}" == "status" ]]; then
  exit 0
fi
exit 0
""",
            )
            prompt_dir = root / "prompts"
            prompt_dir.mkdir()
            (prompt_dir / "prompt.md").write_text("hello", encoding="utf-8")
            codex_home = root / "codex-home"
            codex_home.mkdir()
            codex_home.chmod(stat.S_IRUSR | stat.S_IXUSR)
            original_path = os.environ.get("PATH")
            original_codex_home = os.environ.get("CODEX_HOME")
            os.environ["PATH"] = f"{fake_bin}:{original_path}"
            os.environ["CODEX_HOME"] = str(codex_home)
            try:
                with self.assertRaises(LokiError):
                    check_prereqs("codex", [prompt_dir], ["prompt.md"])
            finally:
                codex_home.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                if original_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = original_path
                if original_codex_home is None:
                    os.environ.pop("CODEX_HOME", None)
                else:
                    os.environ["CODEX_HOME"] = original_codex_home


if __name__ == "__main__":
    unittest.main()
