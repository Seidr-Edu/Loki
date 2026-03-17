from __future__ import annotations

import argparse
from pathlib import Path

from .runtime import (
    LokiError,
    RunOptions,
    check_prereqs,
    execute_run,
    normalize_prompt_dirs,
    parse_template_vars,
    print_error,
    validate_provider,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m loki_runtime")
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_cmd = subparsers.add_parser("check-prereqs")
    check_cmd.add_argument("--provider", required=True)
    check_cmd.add_argument("--prompts-dir", action="append", default=[])
    check_cmd.add_argument("--required-template", action="append", default=[])

    run_cmd = subparsers.add_parser("run")
    run_cmd.add_argument("--provider", required=True)
    run_cmd.add_argument("--workspace-dir", required=True)
    run_cmd.add_argument("--input-diagram-path", required=True)
    run_cmd.add_argument("--events-log", required=True)
    run_cmd.add_argument("--stderr-log", required=True)
    run_cmd.add_argument("--output-last-message", required=True)
    run_cmd.add_argument("--event-type", required=True)
    run_cmd.add_argument("--phase", required=True)
    run_cmd.add_argument("--iteration", required=True)
    run_cmd.add_argument("--prompt-template", required=True)
    prompt_source = run_cmd.add_mutually_exclusive_group(required=True)
    prompt_source.add_argument("--prompts-dir")
    prompt_source.add_argument("--prompt-set")
    run_cmd.add_argument("--template-var", action="append", default=[])
    run_cmd.add_argument("--extra-dir", action="append", default=[])

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "check-prereqs":
            validate_provider(args.provider)
            prompt_dirs = normalize_prompt_dirs(prompt_dirs=args.prompts_dir)
            check_prereqs(args.provider, prompt_dirs, args.required_template)
            return 0

        validate_provider(args.provider)
        prompt_dirs = normalize_prompt_dirs(
            prompt_dirs=[args.prompts_dir] if args.prompts_dir else [],
            prompt_set=args.prompt_set,
        )
        template_vars = parse_template_vars(args.template_var)
        options = RunOptions(
            provider=args.provider,
            workspace_dir=Path(args.workspace_dir),
            input_diagram_path=Path(args.input_diagram_path),
            events_log=Path(args.events_log),
            stderr_log=Path(args.stderr_log),
            output_last_message=Path(args.output_last_message),
            event_type=args.event_type,
            phase=args.phase,
            iteration=args.iteration,
            prompt_template=args.prompt_template,
            prompt_dirs=prompt_dirs,
            template_vars=template_vars,
            extra_dirs=[Path(value) for value in args.extra_dir],
        )
        return execute_run(options)
    except LokiError as exc:
        print_error(str(exc))
        return 1
