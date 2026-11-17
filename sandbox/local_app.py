"""Guard the complete application before importing its routers."""
from guard import install

install()

from main import app
from database import engine
from sqlalchemy import text


@app.get('/api/collab/status')
def collab_status():
    with engine.connect() as connection:
        fixture = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=1')).scalar_one()
    return {'environment': 'external-collaboration', 'data': 'synthetic', 'fixture_version': fixture,
            'production_access': False, 'external_integrations': 'disabled'}


# main mounts the SPA at '/'; the health route must precede that catch-all.
app.router.routes.insert(0, app.router.routes.pop())
