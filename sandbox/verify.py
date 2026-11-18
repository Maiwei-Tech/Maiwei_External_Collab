"""Run in the web container; tests only synthetic fixtures and local HTTP."""
import json
import os
import re
import socket
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from guard import install
config = install()


def request(path, *, token=None, method='GET', payload=None, expected=200):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = Request('http://127.0.0.1:8000' + path,
                  data=None if payload is None else json.dumps(payload).encode(), headers=headers, method=method)
    try:
        with urlopen(req, timeout=30) as response:
            code, body = response.status, response.read()
    except HTTPError as error:
        code, body = error.code, error.read()
    if code != expected:
        raise RuntimeError(f'{method} {path}: expected {expected}, got {code}')
    return json.loads(body) if body else None


def login(username):
    password = os.environ['COLLAB_ADMIN_PASSWORD' if username == 'demo_admin' else 'COLLAB_USER_PASSWORD']
    return request('/api/auth/login', method='POST', payload={'username': username, 'password': password})['access_token']


def main():
    status = request('/api/collab/status')
    if status.get('data') != 'synthetic':
        raise RuntimeError('Not the collaboration fixture environment')
    request('/api/auth/me', expected=401)
    # Exercise the same login and menu endpoints used by the shipped frontend.
    frontend_login = request('/api/login', method='POST', payload={
        'username': 'demo_ops_a', 'password': os.environ['COLLAB_USER_PASSWORD']})
    if not frontend_login.get('success'):
        raise RuntimeError('Frontend login failed')
    frontend_token = frontend_login['data']['accessToken']
    userinfo = request('/api/userinfo', token=frontend_token)
    routes = request('/get-async-routes', token=frontend_token)
    if userinfo['data']['username'] != 'demo_ops_a' or not routes.get('data'):
        raise RuntimeError('Frontend identity or route delivery failed')
    with urlopen('http://127.0.0.1:8000/', timeout=30) as response:
        page = response.read().decode('utf-8')
    scripts = re.findall(r'<script[^>]+src="(/assets/[^"<>]+)"', page)
    if 'id="app"' not in page or not scripts:
        raise RuntimeError('Built frontend is missing')
    for source in scripts:
        with urlopen('http://127.0.0.1:8000' + source, timeout=30) as response:
            if response.status != 200 or 'javascript' not in response.headers.get('Content-Type', ''):
                raise RuntimeError('Frontend entry asset is unavailable')
    a, b, admin = login('demo_ops_a'), login('demo_ops_b'), login('demo_admin')
    a_stores = request('/api/stores/me/visible', token=a)
    b_stores = request('/api/stores/me/visible', token=b)
    if {x['name'] for x in a_stores} != {'DEMO-A-US'} or {x['name'] for x in b_stores} != {'DEMO-B-US'}:
        raise RuntimeError('Store ACL fixtures differ from expected independent scopes')
    request('/api/stores', token=a, expected=403)
    request('/api/stores', token=admin)
    created = request('/api/todos', token=a, method='POST', payload={'title': 'DEMO verification ' + uuid.uuid4().hex[:8]})
    try:
        own = request('/api/todos', token=a)
        other = request('/api/todos', token=b)
        if created['id'] not in {x['id'] for x in own} or created['id'] in {x['id'] for x in other}:
            raise RuntimeError('Personal todo isolation failed')
        request(f"/api/todos/{created['id']}", token=b, method='DELETE', expected=404)
    finally:
        request(f"/api/todos/{created['id']}", token=a, method='DELETE')
    for address in [('example.invalid', 443), ('192.0.2.1', 5432)]:
        try:
            socket.create_connection(address, timeout=1)
        except OSError as error:
            if 'disabled' not in str(error):
                raise RuntimeError('Expected an explicit connection guard refusal') from None
        else:
            raise RuntimeError('External connection guard did not reject the request')
    from sqlalchemy import create_engine, text
    from db_url import build_board_db_url
    engine = create_engine(build_board_db_url(charset=True))
    with engine.connect() as connection:
        if connection.execute(text('SELECT COUNT(*) FROM collab_demo_sales')).scalar_one() != 84:
            raise RuntimeError('Synthetic sales fixture is incomplete')
        if connection.execute(text('SELECT COUNT(*) FROM productList WHERE sku LIKE \'DEMO-%\'')).scalar_one() != 6:
            raise RuntimeError('Synthetic product fixture is incomplete')
    engine.dispose()
    print('PASS: frontend assets/login/routes, protected routes, store ACL, todo create/delete/isolation, synthetic MySQL rows, outbound refusal')
    from verify_pages import verify
    verify(request, admin, a, b)


if __name__ == '__main__':
    main()
