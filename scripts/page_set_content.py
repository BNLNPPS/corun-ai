#!/usr/bin/env python3
"""Replace the text of one existing Page version in place, keeping its version number.

Every save through the API or the UI creates the next version. This script is
for the case where a version is to be corrected without becoming a new one
(the version is new and nothing cites it yet). It changes `content` and
re-renders `content_rendered` with the API's own Markdown renderer, the same
call a save makes; title, status, data, tags, is_current and the version
number are left as they are.

Usage (on the host, against the deployed tree):
    /var/www/corun-ai/.venv/bin/python /var/www/corun-ai/scripts/page_set_content.py \
        --group <page group_id> --version <n> --file <markdown file> --sha256 <expected> [--dry-run]

The file's SHA-256 must equal --sha256, so the text that lands is the text
that was handed over. Exit 0 on success, 1 on any failure.
"""
import argparse
import hashlib
import os
import sys
import traceback
from pathlib import Path

THIS = Path(__file__).resolve()
SRC = THIS.parent.parent / 'src'
sys.path.insert(0, str(SRC))
os.environ['DJANGO_SETTINGS_MODULE'] = 'corun_project.settings'
import django  # noqa: E402
django.setup()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--group', required=True, help='Page group_id')
    ap.add_argument('--version', required=True, type=int, help='Version number to change in place')
    ap.add_argument('--file', required=True, help='UTF-8 Markdown file holding the new content')
    ap.add_argument('--sha256', required=True, help='Expected SHA-256 of the file')
    ap.add_argument('--title', help='Also set the page title (data.title); other data keys stay')
    ap.add_argument('--dry-run', action='store_true', help='Check everything, write nothing')
    args = ap.parse_args()

    from django.db import transaction
    from corun_app.models import Page
    from corun_app.api.views import _render_markdown

    raw = Path(args.file).read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != args.sha256.lower():
        print(f'ERROR: {args.file} has sha256 {got}, expected {args.sha256}', file=sys.stderr)
        return 1
    content = raw.decode('utf-8')

    try:
        with transaction.atomic():
            page = Page.objects.select_for_update().only('id', 'version', 'content', 'content_rendered', 'data').get(
                group_id=args.group, version=args.version)
            before = hashlib.sha256(page.content.encode('utf-8')).hexdigest()
            print(f'Page {page.id} group {args.group} v{page.version}: '
                  f'{len(page.content.encode("utf-8"))} bytes, sha256 {before}, title {(page.data or {}).get("title")!r}')
            if args.dry_run:
                print('Dry run: nothing written.')
                return 0
            page.content = content
            page.content_rendered = _render_markdown(content)
            fields = ['content', 'content_rendered', 'modified_at']
            if args.title is not None:
                page.data = {**(page.data or {}), 'title': args.title}
                fields.append('data')
            page.save(update_fields=fields)
    except Page.DoesNotExist:
        print(f'ERROR: no Page with group_id {args.group} and version {args.version}', file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc()
        return 1

    row = Page.objects.only('content', 'data').get(group_id=args.group, version=args.version)
    stored = row.content
    after = hashlib.sha256(stored.encode('utf-8')).hexdigest()
    print(f'Stored: {len(stored.encode("utf-8"))} bytes, sha256 {after}, title {(row.data or {}).get("title")!r}')
    if after != got:
        print('ERROR: the stored content does not match the file', file=sys.stderr)
        return 1
    if args.title is not None and (row.data or {}).get('title') != args.title:
        print('ERROR: the stored title does not match --title', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
