"""Check that the worker's Claude CLI reaches an MCP server: the worker's CLI, job environment and .mcp.json.

Usage:
    cd /var/www/corun-ai
    .venv/bin/python scripts/check_claude_mcp.py [SERVER] [--tool epicprod_campaign_status] [--model sonnet]

Run it after a Claude Code update, and after a change to an MCP_SERVERS address or token (docs/deployment.md
§ swf-testbed MCP access). The model calls the tool once. The verdict comes from the CLI's own event stream,
never from the model's text: a job without its MCP server still answers. Exit status 0 when the tool returned
a result without an error.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import worker  # noqa: E402  (sets Django up)
from corun_app.models import MCP_SERVERS  # noqa: E402


def text_of(content):
    if isinstance(content, list):
        return ' '.join(part.get('text', '') for part in content if isinstance(part, dict))
    return str(content or '')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('server', nargs='?', default='swf-testbed', choices=sorted(MCP_SERVERS))
    parser.add_argument('--tool', default='epicprod_campaign_status')
    parser.add_argument('--model', default='sonnet')
    args = parser.parse_args()

    claude = worker._find_claude()
    env = worker._job_env()
    full_name = f'mcp__{args.server}__{args.tool}'
    # The flags of worker.py _start_job, with the event stream in place of the single JSON result.
    cmd = [claude, '-p', '--system-prompt', 'You check that a tool answers.',
           '--output-format', 'stream-json', '--verbose', '--model', args.model,
           '--permission-mode', 'bypassPermissions',
           '--mcp-config', '.mcp.json', '--allowedTools', 'mcp__*']
    ask = (f'Call the tool {full_name} exactly once, with no arguments, then reply with the single word ok. '
           'If the tool is not available, reply with the single word missing.')
    version = subprocess.run([claude, '--version'], capture_output=True, text=True, env=env).stdout.strip()
    started = time.time()
    with tempfile.TemporaryDirectory(prefix='claude-mcp-check-') as job_dir:
        conf = {'mcpServers': {args.server: MCP_SERVERS[args.server]['config']}}
        (Path(job_dir) / '.mcp.json').write_text(json.dumps(conf))
        run = subprocess.run(cmd, input=ask, capture_output=True, text=True, cwd=job_dir, timeout=600, env=env)

    status, tools, calls, results = 'not reported', set(), {}, {}
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        for server in event.get('mcp_servers') or []:
            if server.get('name') == args.server:
                status = ' '.join(str(server[key]) for key in ('status', 'error') if server.get(key))
        tools.update(name for name in event.get('tools') or []
                     if isinstance(name, str) and name.startswith(f'mcp__{args.server}__'))
        message = event.get('message')
        for part in (message.get('content') if isinstance(message, dict) else None) or []:
            if not isinstance(part, dict):
                continue
            if part.get('type') == 'tool_use':
                calls[part.get('id')] = part.get('name')
            elif part.get('type') == 'tool_result':
                results[part.get('tool_use_id')] = (bool(part.get('is_error')), text_of(part.get('content')))

    answered = [results[call] for call, name in calls.items() if name == full_name and call in results]
    ok = run.returncode == 0 and any(not failed for failed, _ in answered)
    print(f"{'PASS' if ok else 'FAIL'}  {args.server}  {conf['mcpServers'][args.server].get('url', 'stdio')}  "
          f"{version}  {time.time() - started:.0f}s")
    print(f'server status at start: {status}; tools listed at start: {len(tools)}')
    for failed, text in answered:
        print(f"{args.tool}: {'error' if failed else 'result'}, {len(text)} characters: {text[:300]}")
    if not answered:
        print(f'{args.tool}: never returned; calls made: {sorted(set(calls.values())) or "none"}')
    if not ok:
        print(run.stderr[-1500:], file=sys.stderr)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
