"""Minimal MySQL tables queried by the demo homepage, operations queue and shipment list."""
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import inspect, text

from guard import MYSQL

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS user_ids (
        id INT PRIMARY KEY AUTO_INCREMENT, `用户 ID` VARCHAR(100), `联系手机` VARCHAR(40),
        `账号状态` VARCHAR(40), `姓名` VARCHAR(100), `部门` VARCHAR(255)
    )""",
    """CREATE TABLE IF NOT EXISTS team_staff_structure (
        id INT PRIMARY KEY AUTO_INCREMENT, shop_staff VARCHAR(100),
        group_name VARCHAR(100), superior VARCHAR(100)
    )""",
    """CREATE TABLE IF NOT EXISTS monthly_exchange_rate (
        year INT, month INT, currency_code VARCHAR(8),
        rate_to_usd DECIMAL(10,4), rate_to_cny DECIMAL(10,4),
        PRIMARY KEY(year,month,currency_code)
    )""",
    """CREATE TABLE IF NOT EXISTS sale_all (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, sid VARCHAR(20) COLLATE utf8mb4_0900_ai_ci NOT NULL, sku VARCHAR(100),
        ASIN VARCHAR(20), MSKU VARCHAR(100), order_time DATETIME NOT NULL,
        currency VARCHAR(8) NOT NULL, Revenue DECIMAL(12,2), Sales INT,
        UNIQUE KEY ux_offer_date(sid,ASIN,MSKU,order_time), KEY ix_sale_day(order_time)
    )""",
    """CREATE TABLE IF NOT EXISTS margin (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, sid INT NOT NULL,
        asin VARCHAR(20), msku VARCHAR(100), datetime DATETIME NOT NULL,
        Currency VARCHAR(8) NOT NULL, Gross_profit DECIMAL(12,2),
        UNIQUE KEY ux_offer_date(sid,asin,msku,datetime), KEY ix_margin_day(datetime)
    )""",
    """CREATE TABLE IF NOT EXISTS ad_bid_tier_snapshot_v2 (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, snapshot_date DATE NOT NULL, shop_name VARCHAR(120),
        risk_status VARCHAR(120), business_tier VARCHAR(100)
    )""",
    """CREATE TABLE IF NOT EXISTS listing (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, sid VARCHAR(20) COLLATE utf8mb4_0900_ai_ci NOT NULL, asin VARCHAR(20) NOT NULL,
        seller_sku VARCHAR(100) NOT NULL, local_sku VARCHAR(100), local_name VARCHAR(255), item_name VARCHAR(255),
        small_image_url TEXT, status CHAR(1) NOT NULL, is_delete CHAR(1) NOT NULL DEFAULT '0',
        total_volume VARCHAR(16), fourteen_volume VARCHAR(16), thirty_volume VARCHAR(16), synced_at DATETIME,
        UNIQUE KEY ux_offer(sid,asin,seller_sku), KEY ix_listing_local(local_sku)
    )""",
    """CREATE TABLE IF NOT EXISTS fba_v2 (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, sid VARCHAR(20), asin VARCHAR(20), seller_sku VARCHAR(100)
    )""",
    """CREATE TABLE IF NOT EXISTS fba_history (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, sid VARCHAR(20) COLLATE utf8mb4_0900_ai_ci NOT NULL, asin VARCHAR(20) NOT NULL,
        msku VARCHAR(100) NOT NULL, `time` DATETIME NOT NULL, fba_available VARCHAR(20),
        UNIQUE KEY ux_history(sid,asin,msku,`time`)
    )""",
    """CREATE TABLE IF NOT EXISTS shipping_process (
        serial_number VARCHAR(100) PRIMARY KEY, status VARCHAR(24), end_time DATETIME,
        create_time DATETIME, delivery_date DATE
    )""",
    """CREATE TABLE IF NOT EXISTS sku_details (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, serial_number VARCHAR(100) NOT NULL,
        delivery_store VARCHAR(120) NOT NULL, sku_code VARCHAR(100) NOT NULL,
        actual_quantity INT, plan_quantity INT,
        UNIQUE KEY ux_shipment_sku(serial_number,delivery_store,sku_code)
    )""",
    """CREATE TABLE IF NOT EXISTS restock_suggestion_daily_snapshot (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, snapshot_date DATE NOT NULL, generated_at DATETIME NOT NULL,
        shop VARCHAR(120) NOT NULL, operator_name VARCHAR(100) NOT NULL, asin VARCHAR(20) NOT NULL,
        seller_sku VARCHAR(100) NOT NULL, local_sku VARCHAR(100) NOT NULL,
        product_name VARCHAR(255), english_name VARCHAR(255), grade VARCHAR(10), stock_days DECIMAL(8,2),
        fba_available INT, daily_sales DECIMAL(8,2), bridge_state VARCHAR(30),
        month_profit_cny DECIMAL(12,2), restock_method VARCHAR(60),
        suggested_total_qty INT NOT NULL DEFAULT 0, suggested_air_qty INT NOT NULL DEFAULT 0,
        suggested_kahang_qty INT NOT NULL DEFAULT 0, suggested_sea_qty INT NOT NULL DEFAULT 0,
        ops_suggested_air_qty INT, ops_suggested_kahang_qty INT, ops_suggested_sea_qty INT,
        ops_updated_at DATETIME, payload_json JSON,
        UNIQUE KEY ux_restock(snapshot_date,shop,asin,seller_sku)
    )""",
    """CREATE TABLE IF NOT EXISTS puhuo_listing_grade_snapshot (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, snapshot_date DATE NOT NULL, sid INT NOT NULL,
        shop_name VARCHAR(120), merchandising VARCHAR(100), asin VARCHAR(20),
        seller_sku VARCHAR(100), local_sku VARCHAR(100), grade VARCHAR(8),
        shelf_date DATE, fba_available INT, sales_90d_per_day DECIMAL(8,2),
        created_at DATETIME, updated_at DATETIME,
        UNIQUE KEY ux_grade(snapshot_date,sid,asin,seller_sku)
    )""",
    """CREATE TABLE IF NOT EXISTS ops_action_log (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, proposal_id VARCHAR(64) NOT NULL, action VARCHAR(40) NOT NULL,
        actor VARCHAR(100), status VARCHAR(24), request_json JSON, result_json JSON,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, executed_at DATETIME,
        KEY ix_action_offer(action,status,proposal_id,id)
    )""",
    """CREATE TABLE IF NOT EXISTS erp_purchase_plans (
        id BIGINT PRIMARY KEY AUTO_INCREMENT, plan_sn VARCHAR(80) NOT NULL, sku VARCHAR(100),
        quantity_plan INT, create_time DATETIME, creator_real_name VARCHAR(100),
        status INT, status_text VARCHAR(40), KEY ix_demo_plan_sku(sku,create_time)
    )""",
)


def demo_offers():
    for number in range(1, 7):
        group = 'A' if number <= 3 else 'B'
        yield {'number': number, 'sid': 91001 if group == 'A' else 91002,
               'shop': f'DEMO-{group}-US', 'operator': '演示运营甲' if group == 'A' else '演示运营乙',
               'asin': f'B0DEMO{number:04}', 'seller': f'DEMO-SELLER-{number:03}',
               'sku': f'DEMO-SKU-{number:03}', 'name': f'演示商品{number}'}


def seed_sales(connection, offers, today):
    sales = []
    rates = set()
    # Include the previous-year comparison. Source rows are dated on completed days only.
    for lookback in (0, 365):
        for offset in range(1, 45):
            day = today - timedelta(days=lookback+offset)
            rates.add((day.year, day.month))
            for offer in offers:
                units = (offer['number'] * 3 + offset) % (8 if lookback else 11)
                sales.append({**offer, 'day': day, 'units': units, 'revenue': units * Decimal('12.50'),
                              'profit': units * Decimal('21.25')})
    connection.execute(text("""INSERT INTO monthly_exchange_rate
        (year,month,currency_code,rate_to_usd,rate_to_cny)
        VALUES (:year,:month,'USD',1,7.20)"""),
        [{'year': year, 'month': month} for year, month in sorted(rates)])
    connection.execute(text("""INSERT INTO sale_all (sid,sku,ASIN,MSKU,order_time,currency,Revenue,Sales)
        VALUES (:sid,:sku,:asin,:seller,:day,'USD',:revenue,:units)"""), sales)
    connection.execute(text("""INSERT INTO margin (sid,asin,msku,datetime,Currency,Gross_profit)
        VALUES (:sid,:asin,:seller,:day,'CNY',:profit)"""), sales)
    connection.execute(text("""INSERT INTO ad_bid_tier_snapshot_v2 (snapshot_date,shop_name,risk_status,business_tier)
        VALUES (:day,'DEMO-A-US','高 ACOS','高花费'), (:day,'DEMO-B-US','','正常竞价')"""),
        {'day': today-timedelta(days=1)})


def seed_operations(connection, offers, now):
    today = now.date()
    stock = (0, 8, 90, 0, 12, 96)
    advice_qty = (24, 10, 0, 18, 8, 0)
    for offer, remaining, suggestion in zip(offers, stock, advice_qty):
        i = offer['number']
        p = {**offer, 'now': now, 'today': today, 'stock': remaining, 'qty': suggestion,
             'days': remaining / 2, 'bridge': 'gap' if remaining == 0 else 'covered',
             'grade': 'A' if suggestion == 0 else 'B'}
        connection.execute(text("""INSERT INTO listing
            (sid,asin,seller_sku,local_sku,local_name,item_name,status,total_volume,fourteen_volume,thirty_volume,synced_at)
            VALUES (:sid,:asin,:seller,:sku,:name,:name,'1','14','28','60',:now)"""), p)
        if i in (1, 3, 4, 6):
            # Positive stock history proves launch even when the current snapshot is out of stock.
            connection.execute(text("""INSERT INTO fba_history (sid,asin,msku,`time`,fba_available)
                VALUES (:sid,:asin,:seller,:launched,'12')"""), {**p, 'launched': today-timedelta(days=18)})
        connection.execute(text("""INSERT INTO restock_suggestion_daily_snapshot
            (snapshot_date,generated_at,shop,operator_name,asin,seller_sku,local_sku,product_name,english_name,grade,
             stock_days,fba_available,daily_sales,bridge_state,month_profit_cny,restock_method,
             suggested_total_qty,suggested_air_qty,payload_json)
            VALUES (:today,:now,:shop,:operator,:asin,:seller,:sku,:name,'Demo product',:grade,
             :days,:stock,2,:bridge,42.50,'空运',:qty,:qty,'{}')"""), p)
    for i in (1, 2, 4, 5):
        offer = offers[i-1]
        p = {**offer, 'shipment': f'DEMO-SHIP-{i:03}', 'sent': today-timedelta(days=21 if i in (1,4) else 3),
             'quantity': 20+2*i}
        connection.execute(text("""INSERT INTO shipping_process (serial_number,status,end_time,create_time,delivery_date)
            VALUES (:shipment,'APPROVED',:sent,:sent,:sent)"""), p)
        connection.execute(text("""INSERT INTO sku_details (serial_number,delivery_store,sku_code,actual_quantity,plan_quantity)
            VALUES (:shipment,:shop,:sku,:quantity,:quantity)"""), p)


def populate_business_pages(engine):
    from page_fixtures import PAGE_FIXTURE
    from restock_board.stage_action_schema import DDL as STAGE_ACTION_DDL

    target = (engine.url.host, engine.url.port, engine.url.database, engine.url.username)
    if target != MYSQL:
        raise RuntimeError('Page fixtures require the isolated MySQL database')
    # MySQL DDL commits implicitly. A named lock covers schema preparation and
    # one separate transaction for seed rows + marker so retries cannot duplicate rows.
    with engine.connect() as connection:
        locked = connection.execute(text("SELECT GET_LOCK('collab-page-fixture', 30)")).scalar_one()
        connection.commit()
        if locked != 1:
            raise RuntimeError('Could not acquire the MySQL page fixture lock')
        try:
            core = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=1')).scalar_one()
            applied = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=2')).scalar_one_or_none()
            if core != 'synthetic-core-v1':
                raise RuntimeError('Unexpected MySQL fixture base')
            if applied not in (None, PAGE_FIXTURE):
                raise RuntimeError('Unknown MySQL page fixture version')
            for statement in (*SCHEMA, STAGE_ACTION_DDL):
                connection.execute(text(statement))
            shared_columns = (
                ('productList', 'is_combo', 'TINYINT NOT NULL DEFAULT 0'),
                ('user_ids', '`姓名`', 'VARCHAR(100)'),
                ('user_ids', '`部门`', 'VARCHAR(255)'),
            )
            for table, column, definition in shared_columns:
                existing = {c['name'] for c in inspect(connection).get_columns(table)}
                if column.strip('`') not in existing:
                    connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {definition}'))
            # The workbench compares listing.sid to CAST(amz_shop_list.sid AS CHAR).
            # On MySQL 8 the cast uses the connection's 0900 collation.
            for table in ('listing', 'sale_all', 'fba_history'):
                sid_collation = connection.execute(text("""
                    SELECT collation_name FROM information_schema.columns
                    WHERE table_schema=DATABASE() AND table_name=:table AND column_name='sid'
                """), {'table': table}).scalar_one()
                if sid_collation != 'utf8mb4_0900_ai_ci':
                    connection.execute(text(f'''
                        ALTER TABLE {table} MODIFY COLUMN sid VARCHAR(20) COLLATE utf8mb4_0900_ai_ci NOT NULL
                    '''))
            connection.commit()
            if applied == PAGE_FIXTURE:
                return
            with connection.begin():
                now = datetime.now()
                offers = list(demo_offers())
                seed_sales(connection, offers, now.date())
                seed_operations(connection, offers, now)
                connection.execute(text('INSERT INTO collab_fixture_manifest VALUES (2,:version)'),
                                   {'version': PAGE_FIXTURE})
        finally:
            connection.rollback()
            connection.execute(text("SELECT RELEASE_LOCK('collab-page-fixture')"))
