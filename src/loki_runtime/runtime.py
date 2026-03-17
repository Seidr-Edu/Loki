from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from tempfile import NamedTemporaryFile


SUPPORTED_PROVIDERS = {"codex", "claude"}
SUPPORTED_PROMPT_SETS = {"shared-test-port"}


class LokiError(RuntimeError):
    """Raised for user-facing runtime errors."""


@dataclass(frozen=True)
class RunOptions:
    provider: str
    workspace_dir: Path
    input_diagram_path: Path
    events_log: Path
    stderr_log: Path
    output_last_message: Path
    event_type: str
    phase: str
    iteration: str
    prompt_template: str
    prompt_dirs: list[Path]
    template_vars: dict[str, str]
    extra_dirs: list[Path]


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def emit_event(events_log: Path, event_type: str, provider: str, phase: str, iteration: str) -> None:
    payload = {
        "type": event_type,
        "adapter": provider,
        "phase": phase,
        "iteration": iteration,
        "time": utc_timestamp(),
    }
    with events_log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, separators=(",", ":")))
        handle.write("\n")


def shared_prompt_dir(prompt_set: str) -> Path:
    if prompt_set not in SUPPORTED_PROMPT_SETS:
        raise LokiError(f"Unsupported prompt set: {prompt_set}")
    base = resources.files("loki_runtime")
    return Path(str(base / "prompts" / prompt_set))


def validate_provider(provider: str) -> str:
    if provider not in SUPPORTED_PROVIDERS:
        raise LokiError(f"Unsupported provider: {provider}")
    return provider


def parse_template_vars(pairs: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for pair in pairs:
        if "=" not in pair:
            raise LokiError(f"Invalid template var (expected KEY=VALUE): {pair}")
        key, value = pair.split("=", 1)
        parsed[key] = value
    return parsed


def normalize_prompt_dirs(prompt_dirs: list[str] | None = None, prompt_set: str | None = None) -> list[Path]:
    dirs: list[Path] = []
    for raw in prompt_dirs or []:
        dirs.append(Path(raw))
    if prompt_set:
        dirs.append(shared_prompt_dir(prompt_set))
    return dirs


def validate_required_templates(required_templates: list[str], prompt_dirs: list[Path]) -> None:
    for template_name in required_templates:
        resolve_template_path(template_name, prompt_dirs)


def resolve_template_path(template_name: str, prompt_dirs: list[Path]) -> Path:
    for prompt_dir in prompt_dirs:
        candidate = prompt_dir / template_name
        if candidate.is_file():
            return candidate
    joined = ", ".join(str(path) for path in prompt_dirs) or "<none>"
    raise LokiError(f"Prompt template not found: {template_name} (searched: {joined})")


def render_template(template_name: str, prompt_dirs: list[Path], template_vars: dict[str, str]) -> str:
    template_path = resolve_template_path(template_name, prompt_dirs)
    content = template_path.read_text(encoding="utf-8")
    for key, value in template_vars.items():
        content = content.replace("${" + key + "}", value)
    return content


def _check_writable(path: Path) -> bool:
    return os.access(path, os.W_OK)


def check_prereqs(provider: str, prompt_dirs: list[Path], required_templates: list[str]) -> None:
    validate_provider(provider)
    validate_required_templates(required_templates, prompt_dirs)
    if provider == "codex":
        _check_codex_prereqs()
        return
    _check_claude_prereqs()


def _check_codex_prereqs() -> None:
    if shutil.which("codex") is None:
        raise LokiError("codex CLI not found. Install Codex CLI and ensure 'codex' is on PATH.")

    codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    session_dir = codex_home / "sessions"
    if codex_home.exists() and not _check_writable(codex_home):
        raise LokiError(
            "codex CLI home is not writable: "
            f"{codex_home}\nFix ownership/permissions, for example:\n  sudo chown -R $(whoami) \"{codex_home}\""
        )
    if session_dir.exists() and not _check_writable(session_dir):
        raise LokiError(
            "codex CLI session directory is not writable: "
            f"{session_dir}\nFix ownership/permissions, for example:\n  sudo chown -R $(whoami) \"{codex_home}\""
        )

    result = subprocess.run(
        ["codex", "login", "status"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise LokiError(
            "codex CLI is not authenticated.\nRun one of:\n  codex login\n  printenv OPENAI_API_KEY | codex login --with-api-key"
        )


def _check_claude_prereqs() -> None:
    if shutil.which("claude") is None:
        raise LokiError("claude CLI not found. Install Claude Code and ensure 'claude' is on PATH.")
    result = subprocess.run(
        ["claude", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise LokiError(
            "claude CLI is installed but failed a basic health check.\nRun:\n  claude --version\nThen verify the CLI is authenticated/configured for non-interactive use."
        )


def build_codex_command(
    workspace_dir: Path,
    input_diagram_path: Path,
    extra_dirs: list[Path],
    output_last_message: Path,
) -> list[str]:
    input_dir = input_diagram_path.resolve().parent
    cmd = [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--dangerously-bypass-approvals-and-sandbox",
        "--cd",
        str(workspace_dir),
        "--add-dir",
        str(input_dir),
    ]
    for extra_dir in extra_dirs:
        cmd.extend(["--add-dir", str(extra_dir)])
    cmd.extend(["--json", "--output-last-message", str(output_last_message), "-"])
    return cmd


def build_claude_command() -> list[str]:
    return ["claude", "--dangerously-skip-permissions", "--print"]


def execute_run(options: RunOptions) -> int:
    validate_provider(options.provider)
    prompt_text = render_template(options.prompt_template, options.prompt_dirs, options.template_vars)
    emit_event(
        options.events_log,
        event_type=options.event_type,
        provider=options.provider,
        phase=options.phase,
        iteration=options.iteration,
    )
    if options.provider == "codex":
        return _run_codex(options, prompt_text)
    return _run_claude(options, prompt_text)


def _run_codex(options: RunOptions, prompt_text: str) -> int:
    cmd = build_codex_command(
        workspace_dir=options.workspace_dir,
        input_diagram_path=options.input_diagram_path,
        extra_dirs=options.extra_dirs,
        output_last_message=options.output_last_message,
    )
    with options.events_log.open("ab") as stdout_handle, options.stderr_log.open("ab") as stderr_handle:
        result = subprocess.run(
            cmd,
            input=prompt_text.encode("utf-8"),
            stdout=stdout_handle,
            stderr=stderr_handle,
            cwd=options.workspace_dir,
            check=False,
        )
    return result.returncode


def _run_claude(options: RunOptions, prompt_text: str) -> int:
    cmd = build_claude_command()
    with NamedTemporaryFile("wb", delete=False) as response_handle:
        response_path = Path(response_handle.name)
    try:
        with response_path.open("wb") as stdout_handle, options.stderr_log.open("ab") as stderr_handle:
            result = subprocess.run(
                cmd,
                input=prompt_text.encode("utf-8"),
                stdout=stdout_handle,
                stderr=stderr_handle,
                cwd=options.workspace_dir,
                check=False,
            )
        if response_path.exists():
            shutil.copyfile(response_path, options.output_last_message)
        return result.returncode
    finally:
        response_path.unlink(missing_ok=True)


def print_error(message: str) -> None:
    sys.stderr.write(f"{message}\n")
