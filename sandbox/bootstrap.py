"""Initialize empty test databases explicitly. Never called from the web lifespan."""
import os
from datetime import date, timedelta

from guard import install

config = install()

from sqlalchemy import create_engine, inspect, text
from db_url import build_main_db_url, build_board_db_url
from model_registry import register_portal_models
import database

VERSION = 'synthetic-core-v1'


def initialize_portal():
    database.init_db(build_main_db_url(config['database'], charset=False))
    engine = database.engine
    register_portal_models()
    tables = set(inspect(engine).get_table_names())
    if 'collab_fixture_manifest' in tables:
        with engine.connect() as connection:
            existing = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=1')).scalar_one()
        if existing != VERSION:
            raise RuntimeError('Fixture version differs; review sandbox migrations before continuing')
        return
    if tables:
        raise RuntimeError('Refusing to seed a nonempty Portal database without the fixture marker')
    from auth.models import RoleGroup, Role, Department, User
    from auth.utils import get_password_hash
    from stores.models import Store
    from portal.models import MenuDeptAcl, Tool, tool_dept_acl
    from todo.models import Todo, TodoList
    from restock_board.purchase_action_models import PurchaseActionGuard

    # PostgreSQL keeps schema + fixture + marker in a single transaction.
    with engine.begin() as connection:
        database.Base.metadata.create_all(connection)
        from sqlalchemy.orm import Session
        with Session(bind=connection) as session:
            group = RoleGroup(id=1001, name='演示角色组', code='demo')
            admin_role = Role(id=1001, name='演示管理员', code='admin', role_group=group)
            staff_role = Role(id=1002, name='演示员工', code='employee', role_group=group, is_default=True)
            dept_a = Department(id=1001, name='演示运营甲组', head_user_ids=[10002])
            dept_b = Department(id=1002, name='演示运营乙组', head_user_ids=[])
            session.add_all([group, admin_role, staff_role, dept_a, dept_b])
            session.flush()
            users = []
            for uid, login, name, dept, role in [
                (10001, 'demo_admin', '演示管理员', dept_a, admin_role),
                (10002, 'demo_manager', '演示组长', dept_a, staff_role),
                (10003, 'demo_ops_a', '演示运营甲', dept_a, staff_role),
                (10004, 'demo_ops_b', '演示运营乙', dept_b, staff_role),
                (10005, 'demo_buyer', '演示采购', dept_a, staff_role),
            ]:
                password = os.environ['COLLAB_ADMIN_PASSWORD' if role == admin_role else 'COLLAB_USER_PASSWORD']
                user = User(id=uid, username=login, full_name=name, role=role,
                            hashed_password=get_password_hash(password), department=dept,
                            departments=[dept], is_active=True, must_change_password=False)
                users.append(user)
                session.add(user)
            session.flush()
            for sid, name, owner in [(91001, 'DEMO-A-US', users[2]), (91002, 'DEMO-B-US', users[3])]:
                session.add(Store(id=sid, name=name, code=name, platform='Amazon', region='US',
                                  description='完全虚构的测试店铺', owner_user_id=owner.id,
                                  users=[owner], status='active'))
            for dept in (dept_a, dept_b):
                for key in ('tools', 'todos', 'listing', 'supply_chain', 'warehouse', 'warehouse_exception'):
                    session.add(MenuDeptAcl(menu_key=key, department_id=dept.id))
            tool = Tool(name='演示工具', url='https://example.invalid/demo', category='测试',
                        description='模拟数据；此地址不连接任何业务服务', open_mode='newtab')
            session.add(tool)
            session.flush()
            session.execute(tool_dept_acl.insert(), [{'tool_id': tool.id, 'department_id': dept_a.id}])
            for user in users:
                task_list = TodoList(user_id=user.id, name='模拟待办')
                session.add(task_list)
                session.flush()
                session.add(Todo(user_id=user.id, list_id=task_list.id, title='DEMO：检查个人开发环境',
                                 description='虚构任务，可自由修改；不会向外部发送通知。', status='pending'))
            session.add(PurchaseActionGuard(id=1, quota_day=date.today().isoformat(), issued=0))
            session.flush()
            # Explicit fixture IDs must not collide with subsequent UI-created rows.
            for table in ('users', 'departments', 'roles', 'role_groups', 'stores'):
                connection.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT MAX(id) FROM {table}))"))
        connection.execute(text('CREATE TABLE collab_fixture_manifest (id INTEGER PRIMARY KEY, version VARCHAR(80) NOT NULL)'))
        connection.execute(text('INSERT INTO collab_fixture_manifest VALUES (1, :version)'), {'version': VERSION})


def initialize_business():
    engine = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    tables = set(inspect(engine).get_table_names())
    if 'collab_fixture_manifest' in tables:
        with engine.connect() as connection:
            existing = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=1')).scalar_one()
        if existing != VERSION:
            raise RuntimeError('Business fixture version differs')
        return engine
    if tables:
        raise RuntimeError('Refusing to seed a nonempty MySQL database without the fixture marker')
    # These minimal fixtures cover stores and example products, not every BI query.
    ddl = [
        '''CREATE TABLE amz_shop_list (
            id INT PRIMARY KEY, sid INT NOT NULL, Shop_Name VARCHAR(120) NOT NULL,
            person_in_charge VARCHAR(100), Merchandising VARCHAR(100), Marketing_Team VARCHAR(100),
            Country_name_where_the_mall_is_located VARCHAR(60), Store_status VARCHAR(40)
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci''',
        '''CREATE TABLE productList (
            id BIGINT PRIMARY KEY, sku VARCHAR(100) NOT NULL, product_name VARCHAR(255),
            product_developer VARCHAR(100), pic_url TEXT, purchase_price DECIMAL(12,2),
            sku_list JSON, create_time DATETIME, INDEX idx_sku(sku)
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci''',
        '''CREATE TABLE fs_data (
            sku VARCHAR(100) PRIMARY KEY, product_name VARCHAR(255), developer VARCHAR(100),
            supplier_name VARCHAR(255), unit_price DECIMAL(12,2)
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci''',
        '''CREATE TABLE collab_demo_sales (
            id INT PRIMARY KEY, sid VARCHAR(20), sku VARCHAR(100), report_date DATE,
            units INT, amount DECIMAL(12,2), inventory INT
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci''',
    ]
    with engine.begin() as connection:
        for statement in ddl:
            connection.execute(text(statement))
        connection.execute(text('''INSERT INTO amz_shop_list VALUES
            (91001,91001,'DEMO-A-US','演示组长','演示运营甲','演示运营甲组','美国','正常'),
            (91002,91002,'DEMO-B-US','演示运营乙','演示运营乙','演示运营乙组','美国','正常')'''))
        for index in range(1, 7):
            values = {'id': index, 'sku': f'DEMO-SKU-{index:03}', 'name': f'演示商品{index}',
                      'developer': '演示运营甲' if index < 4 else '演示运营乙', 'price': index * 3.25}
            connection.execute(text('''INSERT INTO productList
                (id,sku,product_name,product_developer,purchase_price,sku_list,create_time)
                VALUES (:id,:sku,:name,:developer,:price,'[]','2026-01-01 00:00:00')'''), values)
            connection.execute(text('INSERT INTO fs_data VALUES (:sku,:name,:developer,\'演示供应商\',:price)'), values)
        rows = []
        for day in range(14):
            for sku in range(1, 7):
                rows.append({'id': day * 6 + sku, 'sid': '91001' if sku < 4 else '91002',
                             'sku': f'DEMO-SKU-{sku:03}', 'date': date(2026, 1, 1) + timedelta(days=day),
                             'units': (day + sku) % 8, 'amount': ((day + sku) % 8) * 12.50,
                             'inventory': 0 if sku == 6 else 100 - day * 3})
        connection.execute(text('INSERT INTO collab_demo_sales VALUES (:id,:sid,:sku,:date,:units,:amount,:inventory)'), rows)
        connection.execute(text('CREATE TABLE collab_fixture_manifest (id INT PRIMARY KEY, version VARCHAR(80) NOT NULL)'))
        connection.execute(text('INSERT INTO collab_fixture_manifest VALUES (1,:version)'), {'version': VERSION})
    return engine


if __name__ == '__main__':
    from page_fixtures import populate_portal_pages
    from business_fixtures import populate_business_pages

    initialize_portal()
    business = initialize_business()
    try:
        populate_business_pages(business)
        populate_portal_pages(database.engine)
    finally:
        business.dispose()
    print('READY: local synthetic fixtures for Portal and MySQL.')
