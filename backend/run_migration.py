"""
运行 migrations/ 目录下的 .sql 文件到门户库。
用法: python run_migration.py 001_tool_menu_fields.sql
若省略参数,列出所有 migration 并询问。
"""
import sys
from pathlib import Path
from sqlalchemy import create_engine, text
from config import config
from db_url import build_main_db_url

MIG_DIR = Path(__file__).parent / "migrations"


def run(sql_file: Path):
    db = config['database']
    url = build_main_db_url(db)
    engine = create_engine(url)

    sql_text = sql_file.read_text(encoding='utf-8')
    statements = [s.strip() for s in sql_text.split(';') if s.strip()]

    print(f"Running {sql_file.name} on {db['database']}@{db['host']}")
    with engine.begin() as conn:
        for stmt in statements:
            
            lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith('--')]
            clean = '\n'.join(lines).strip()
            if not clean:
                continue
            print(f"  > {clean[:80]}{'…' if len(clean) > 80 else ''}")
            try:
                conn.execute(text(clean))
            except Exception as e:
                msg = str(e)
                if 'Duplicate column' in msg or 'already exists' in msg:
                    print(f"    (skipped, already applied)")
                else:
                    raise
    print("OK")


if __name__ == '__main__':
    if len(sys.argv) > 1:
        target = MIG_DIR / sys.argv[1]
        if not target.exists():
            print(f"not found: {target}")
            sys.exit(1)
        run(target)
    else:
        files = sorted(MIG_DIR.glob('*.sql'))
        for f in files:
            print(f" - {f.name}")
        print("\npython run_migration.py <file>")
