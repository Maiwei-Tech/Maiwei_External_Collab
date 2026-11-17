import copy
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sandbox'))
from guard import validate_config


class SafetyTests(unittest.TestCase):
    def config(self):
        pg = {'driver': 'postgresql', 'host': 'collab-pg', 'port': 5432,
              'database': 'portal_collab_test', 'username': 'collab_test'}
        mysql = {'host': 'collab-mysql', 'port': 3306,
                 'database': 'business_collab_test', 'username': 'collab_test'}
        return {'database': pg, 'lingxing_db': copy.deepcopy(pg), 'business_db': mysql,
                'board_db': copy.deepcopy(mysql), 'listing': {'database': copy.deepcopy(mysql)}}

    def test_all_connection_routes_fail_closed(self):
        validate_config(self.config())
        for key in ('database', 'lingxing_db', 'business_db', 'board_db', 'listing'):
            for field, wrong in [('host', 'localhost'), ('database', 'unexpected'), ('username', 'root'), ('port', 1234)]:
                with self.subTest(key=key, field=field):
                    config = self.config()
                    target = config[key]['database'] if key == 'listing' else config[key]
                    target[field] = wrong
                    with self.assertRaises(RuntimeError):
                        validate_config(config)

    def test_reset_requires_explicit_test_data_flag(self):
        result = subprocess.run([sys.executable, str(ROOT / 'dev.py'), 'reset'], capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'--confirm-test-data-reset', result.stderr)

    def test_prepare_is_idempotent_and_uses_unique_credentials(self):
        spec = importlib.util.spec_from_file_location('collab_dev', ROOT / 'dev.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            module.ROOT = Path(temporary)
            module.STATE = Path(temporary)
            module.ENV_FILE = module.STATE / 'test.env'
            first = module.prepare()
            self.assertEqual(first, module.prepare())
            self.assertNotEqual(first['TEST_PG_PASSWORD'], first['TEST_MYSQL_PASSWORD'])
            self.assertNotEqual(first['TEST_ADMIN_PASSWORD'], first['TEST_USER_PASSWORD'])
            module.ENV_FILE.write_text('COMPOSE_PROJECT_NAME=some-other-project\n', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                module.prepare()


if __name__ == '__main__':
    unittest.main()
