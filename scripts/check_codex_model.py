"""Check that the worker's Codex CLI runs a model: the worker's own command and environment, a one-line prompt.

Usage:
    cd /var/www/corun-ai
    .venv/bin/python scripts/check_codex_model.py MODEL [--effort xhigh] [--mcp lxr] [--codex PATH]

Run it after installing or updating the Codex CLI, and for a Codex model added to MODEL_CHOICES
(docs/deployment.md § Codex CLI). With --mcp the model calls one tool of that MCP_SERVERS entry, which checks
that tool calls are approved under the worker's flags. Exit status 0 when the model answered.
"""

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import worker  # noqa: E402  (sets Django up)
from codoc_app.codex_runner import build_codex_command  # noqa: E402
from corun_app.models import MCP_SERVERS  # noqa: E402

OUTPUT = 'codex-output.md'


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('model')
    parser.add_argument('--effort', default='low')
    parser.add_argument('--mcp', choices=sorted(MCP_SERVERS), help='have the model call one tool of this server')
    parser.add_argument('--codex', help="a Codex CLI other than the worker's")
    args = parser.parse_args()

    codex = args.codex or worker._find_codex()
    mcp_conf = {args.mcp: MCP_SERVERS[args.mcp]['config']} if args.mcp else None
    cmd, codex_env = build_codex_command(codex, args.model, mcp_conf=mcp_conf, effort=args.effort,
                                         output_last_message=OUTPUT)
    ask = (f'Call one read-only tool of the {args.mcp} MCP server, then reply with the single word ok.'
           if args.mcp else 'Reply with the single word ok.')
    version = subprocess.run([codex, '--version'], capture_output=True, text=True, env=worker._job_env()).stdout.strip()
    started = time.time()
    with tempfile.TemporaryDirectory(prefix='codex-check-') as job_dir:
        run = subprocess.run(cmd, input=ask, capture_output=True, text=True, cwd=job_dir, timeout=600,
                             env={**worker._job_env(), **codex_env})
        answer_file = Path(job_dir) / OUTPUT
        answer = answer_file.read_text().strip() if answer_file.exists() else ''
    ok = run.returncode == 0 and bool(answer)
    print(f"{'PASS' if ok else 'FAIL'}  {args.model}  effort={args.effort}  mcp={args.mcp or '-'}  {version}  "
          f"{codex}  {time.time() - started:.0f}s  answer={answer[:80]!r}")
    if not ok:
        errors = [line for line in (run.stdout + run.stderr).splitlines() if 'ERROR' in line]
        print('\n'.join(errors[:5]) or (run.stdout + run.stderr)[-1500:], file=sys.stderr)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
