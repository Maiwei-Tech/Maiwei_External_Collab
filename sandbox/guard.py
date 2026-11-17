"""Accidental-connection guard; Docker internal network is the independent boundary."""
import os
from pathlib import Path
import socket

PG = ('collab-pg', 5432, 'portal_collab_test', 'collab_test')
MYSQL = ('collab-mysql', 3306, 'business_collab_test', 'collab_test')
DATA = Path('/test-data')
_installed = False


def validate_config(config):
    for section, expected in [(config.get('database', {}), PG), (config.get('lingxing_db', {}), PG),
                              (config.get('business_db', {}), MYSQL), (config.get('board_db', {}), MYSQL),
                              (config.get('listing', {}).get('database', {}), MYSQL)]:
        actual = (section.get('host'), section.get('port'), section.get('database'), section.get('username'))
        if actual != expected:
            raise RuntimeError('Refusing a database outside the collaboration sandbox')
    if config['database'].get('driver') != 'postgresql':
        raise RuntimeError('The sandbox Portal database must be PostgreSQL')


def install():
    global _installed
    required = {'COLLAB_SANDBOX': '1', 'PORTAL_PROCESS_ROLE': 'web',
                'PROMPT_GEN_WORKER_DISABLED': '1', 'SUPPLY_CHAIN_REGISTRATION_DISABLED': '1'}
    if any(os.environ.get(key) != value for key, value in required.items()):
        raise RuntimeError('Use python dev.py up; sandbox process flags are missing')
    from config import config
    validate_config(config)
    if _installed:
        return config
    from sqlalchemy.engine import Engine
    raw_connection = Engine.raw_connection

    def connect(engine, *args, **kwargs):
        target = (engine.url.host, engine.url.port, engine.url.database, engine.url.username)
        if target not in (PG, MYSQL):
            raise RuntimeError('Refusing a non-sandbox SQLAlchemy engine')
        return raw_connection(engine, *args, **kwargs)

    Engine.raw_connection = connect
    addresses = {'127.0.0.1', '::1', 'localhost', PG[0], MYSQL[0]}
    original_resolve = socket.getaddrinfo
    for host in (PG[0], MYSQL[0]):
        addresses.update(row[4][0] for row in original_resolve(host, None))
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_sendto = socket.socket.sendto

    def check(address):
        if isinstance(address, tuple) and address[0] not in addresses:
            raise OSError('External connections are disabled in the collaboration sandbox')

    def resolve(host, *args, **kwargs):
        if host is not None and host not in addresses:
            raise OSError('External DNS lookups are disabled in the collaboration sandbox')
        return original_resolve(host, *args, **kwargs)

    def socket_connect(sock, address):
        check(address)
        return original_connect(sock, address)

    def socket_connect_ex(sock, address):
        check(address)
        return original_connect_ex(sock, address)

    def sendto(sock, data, *args):
        check(args[-1])
        return original_sendto(sock, data, *args)

    socket.getaddrinfo = resolve
    socket.socket.connect = socket_connect
    socket.socket.connect_ex = socket_connect_ex
    socket.socket.sendto = sendto
    _installed = True
    return config
