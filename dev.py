"""Local collaboration stack. Uses only this clone's randomly named Compose project."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
STATE = ROOT / '.local-test'
ENV_FILE = STATE / 'test.env'


def prepare():
    if STATE.is_symlink() or ENV_FILE.is_symlink():
        raise RuntimeError('Local state must not be a symlink')
    STATE.mkdir(exist_ok=True)
    # Nested volume mountpoints must exist beneath the read-only source bind.
    for name in ('static', 'logs', 'data'):
        directory = ROOT / 'backend' / name
        if directory.is_symlink():
            raise RuntimeError('Runtime mountpoints must not be symlinks')
        directory.mkdir(parents=True, exist_ok=True)
    if not ENV_FILE.exists():
        values = {
            'COMPOSE_PROJECT_NAME': 'mw-external-' + secrets.token_hex(6),
            'TEST_PG_PASSWORD': secrets.token_hex(24),
            'TEST_MYSQL_PASSWORD': secrets.token_hex(24),
            'TEST_MYSQL_ROOT_PASSWORD': secrets.token_hex(24),
            'TEST_JWT_SECRET': secrets.token_hex(40),
            'TEST_ADMIN_PASSWORD': 'Demo-' + secrets.token_hex(8),
            'TEST_USER_PASSWORD': 'Demo-' + secrets.token_hex(8),
        }
        with ENV_FILE.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(''.join(f'{key}={value}\n' for key, value in values.items()))
        ENV_FILE.chmod(0o600)
    values = dict(line.split('=', 1) for line in ENV_FILE.read_text(encoding='utf-8').splitlines() if line)
    if not re.fullmatch(r'mw-external-[a-f0-9]{12}', values.get('COMPOSE_PROJECT_NAME', '')):
        raise RuntimeError('Refusing an unexpected Compose project name')
    for key in ('TEST_PG_PASSWORD', 'TEST_MYSQL_PASSWORD', 'TEST_MYSQL_ROOT_PASSWORD',
                'TEST_JWT_SECRET', 'TEST_ADMIN_PASSWORD', 'TEST_USER_PASSWORD'):
        if not re.fullmatch(r'(?:Demo-)?[a-f0-9]{16,80}', values.get(key, '')):
            raise RuntimeError('Invalid local credentials; no containers changed')
    return values


def compose(values, *args):
    env = os.environ.copy()
    env['BUILDX_GIT_INFO'] = '0'
    # Do not allow a shell's unrelated test credentials to override this clone.
    env.update(values)
    command = ['docker', 'compose', '--project-name', values['COMPOSE_PROJECT_NAME'],
               '--env-file', str(ENV_FILE), '-f', str(ROOT / 'compose.yaml'), *args]
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'up', 'stop', 'status', 'verify', 'rebuild', 'reset'])
    parser.add_argument('--confirm-test-data-reset', action='store_true')
    args = parser.parse_args()
    if args.command == 'reset' and not args.confirm_test_data_reset:
        parser.error('reset deletes this clone\'s test data; add --confirm-test-data-reset')
    values = prepare()
    if args.command == 'prepare':
        print('Local credentials: .local-test/test.env (ignored by Git); no database accessed.')
    elif args.command in ('up', 'rebuild', 'reset'):
        if args.command == 'reset':
            compose(values, 'down', '--volumes')
        compose(values, 'build', 'web')
        compose(values, 'up', '-d', '--wait', 'collab-pg', 'collab-mysql')
        compose(values, '--profile', 'setup', 'run', '--rm', 'setup')
        compose(values, 'up', '-d', '--wait', 'web', 'gateway')
        print('Open http://127.0.0.1:18980 ; credentials are in .local-test/test.env.')
    elif args.command == 'stop':
        compose(values, 'stop')
    elif args.command == 'status':
        compose(values, 'ps')
    elif args.command == 'verify':
        compose(values, 'exec', '-T', 'web', 'python', '/app/sandbox/verify.py')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f'{type(error).__name__}: local stack operation failed; inspect the preceding diagnostic.', file=sys.stderr)
        raise SystemExit(1)
