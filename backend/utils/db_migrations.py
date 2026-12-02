import logging
import os
from sqlalchemy import text, inspect
from extensions import db

logger = logging.getLogger(__name__)

def ensure_dmart_sqlite_exists():
    """Idempotently initialize local SQLite database for DMart."""
    try:
        from services.scrapers.dmart_engine.database import DatabaseManager
        from services.scrapers.dmart_engine.config import DB_PATH, SCHEMA_PATH
        
        logger.info(f"🔄 Checking local DMart SQLite database at: {DB_PATH}")
        with DatabaseManager(str(DB_PATH), str(SCHEMA_PATH)) as sqlite_db:
            sqlite_db.connect()
            logger.info("✅ DMart Local SQLite Database and schema verified/created successfully.")
    except Exception as sqlite_err:
        logger.error(f"❌ Failed to initialize DMart Local SQLite database: {sqlite_err}")


def ensure_ddl_schemas_exist(app):
    """Execute raw SQL schemas for tables not represented by SQLAlchemy models."""
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sql_files = [
        os.path.join(backend_dir, 'sql', 'architect_schema.sql'),
        os.path.join(backend_dir, 'sql', '002_create_dynamic_tier_tables.sql')
    ]
    
    try:
        engine = db.engine
        if "postgres" in str(engine.url).lower():
            logger.info("⏩ PostgreSQL database detected: raw MySQL DDL schemas skipped.")
            return
        with engine.connect() as conn:
            def table_exists(table_name):
                check = text("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :tname")
                return conn.execute(check, {"tname": table_name}).scalar() > 0

            for sql_file in sql_files:
                if not os.path.exists(sql_file):
                    logger.warning(f"⏩ SQL schema file not found at: {sql_file}")
                    continue
                
                # Check if architect_schema.sql should be skipped to prevent DDL metadata lock deadlocks
                if os.path.basename(sql_file) == 'architect_schema.sql':
                    if table_exists('raw_google_map_drive_data'):
                        logger.info("⏩ Table `raw_google_map_drive_data` already exists. Skipping DDL schema `architect_schema.sql` to avoid metadata lock deadlocks during rolling updates.")
                        continue
                    
                logger.info(f"🔄 Executing SQL schema file: {sql_file}")
                with open(sql_file, 'r', encoding='utf-8') as f:
                    sql_content = f.read()
                
                # Split statements by semicolon
                statements = sql_content.split(';')
                for stmt in statements:
                    stmt_stripped = stmt.strip()
                    if stmt_stripped:
                        try:
                            conn.execute(text(stmt_stripped))
                        except Exception as stmt_err:
                            # Warning only, as some statements might fail if they already exist or are dialect-specific
                            logger.debug(f"Warning executing DDL statement: {stmt_err}")
                conn.commit()
                logger.info(f"✅ Successfully processed schema file: {sql_file}")
    except Exception as file_err:
        logger.error(f"❌ Failed to process SQL schema DDL: {file_err}")


def seed_initial_category_mappings(app):
    """Seed initial category platforms and synonyms configuration if empty."""
    from model.category_mapping_platforms import CategoryMappingPlatform
    from model.category_mapping_synonyms import CategoryMappingSynonym
    from services.category_sync_service import PLATFORM_CATEGORY_QUERIES, CATEGORY_SYNONYMS
    
    try:
        # 1. Seed CategoryMappingPlatform
        try:
            if db.session.query(CategoryMappingPlatform).count() == 0:
                logger.info("🌱 Seeding initial platform query configurations...")
                for platform, config in PLATFORM_CATEGORY_QUERIES.items():
                    p_cfg = CategoryMappingPlatform(
                        platform_name=platform,
                        query_sql=config['query'].strip(),
                        is_active=True
                    )
                    db.session.add(p_cfg)
                db.session.commit()
                logger.info("✅ Platform configurations seeded successfully.")
        except Exception as e:
            db.session.rollback()
            logger.error(f"❌ Failed to seed CategoryMappingPlatform: {e}")
            
        # 2. Seed CategoryMappingSynonym
        try:
            if db.session.query(CategoryMappingSynonym).count() == 0:
                logger.info("🌱 Seeding initial synonym rules...")
                for raw, canonical in CATEGORY_SYNONYMS.items():
                    syn = CategoryMappingSynonym(
                        raw_value=raw,
                        canonical_value=canonical
                    )
                    db.session.add(syn)
                db.session.commit()
                logger.info("✅ Synonym rules seeded successfully.")
        except Exception as e:
            db.session.rollback()
            logger.error(f"❌ Failed to seed CategoryMappingSynonym: {e}")
    finally:
        db.session.remove()


def run_pending_migrations(app):
    """
    Executes safe, idempotent database migrations.
    Now includes existence checks to prevent "Table doesn't exist" crashes.
    """
    with app.app_context():
        # --- Database Connection Initialization & Verification ---
        import time
        db_host = os.getenv('DB_HOST', 'localhost')
        max_retries = 3
        
        logger.info(f"🔄 Verifying database connection to {db_host}...")
        for attempt in range(1, max_retries + 1):
            try:
                db.session.execute(text('SELECT 1'))
                logger.info(f"✅ Database connection verified. Initializing models via db.create_all()...")
                db.create_all()
                db.session.commit()

                # Idempotently ensure category_mapping schema and relationship table exist on PostgreSQL
                if "postgres" in str(db.engine.url).lower():
                    _category_mapping_ddl = [
                        "CREATE SCHEMA IF NOT EXISTS category_mapping",
                        """CREATE TABLE IF NOT EXISTS category_mapping.business_product_category_mappings (
                              id bigint GENERATED BY DEFAULT AS IDENTITY,
                              business_category_id integer NOT NULL,
                              business_subcategory_id integer NOT NULL,
                              product_category_id integer NOT NULL,
                              mapping_type varchar(40) NOT NULL DEFAULT 'carries_products',
                              status varchar(30) NOT NULL DEFAULT 'APPROVED',
                              approved_by_user_id integer NOT NULL,
                              created_at timestamptz NOT NULL DEFAULT now(),
                              CONSTRAINT pk_bpcm PRIMARY KEY (id),
                              CONSTRAINT uq_bpcm_relationship UNIQUE (business_category_id, business_subcategory_id, product_category_id, mapping_type),
                              CONSTRAINT ck_bpcm_type CHECK (mapping_type = 'carries_products'),
                              CONSTRAINT ck_bpcm_status CHECK (status = 'APPROVED'),
                              CONSTRAINT fk_bpcm_business FOREIGN KEY (business_category_id) REFERENCES public.master_categories(id) ON DELETE RESTRICT,
                              CONSTRAINT fk_bpcm_subcategory FOREIGN KEY (business_subcategory_id) REFERENCES public.master_categories(id) ON DELETE RESTRICT,
                              CONSTRAINT fk_bpcm_product FOREIGN KEY (product_category_id) REFERENCES public.product_category_master(id) ON DELETE RESTRICT,
                              CONSTRAINT fk_bpcm_approver FOREIGN KEY (approved_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT
                            )""",
                        """DO $$
                        DECLARE
                            rel oid := to_regclass('category_mapping.business_product_category_mappings');
                            pairs text[][] := ARRAY[
                                ARRAY['business_product_category_mappings_pkey', 'pk_bpcm'],
                                ARRAY['business_product_category_mappings_business_category_id_fkey', 'fk_bpcm_business'],
                                ARRAY['business_product_category_mappings_business_subcategory_id_fkey', 'fk_bpcm_subcategory'],
                                ARRAY['business_product_category_mappings_product_category_id_fkey', 'fk_bpcm_product'],
                                ARRAY['business_product_category_mappings_approved_by_user_id_fkey', 'fk_bpcm_approver']
                            ];
                            i int;
                        BEGIN
                            IF rel IS NOT NULL THEN
                                FOR i IN 1..array_length(pairs, 1) LOOP
                                    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = rel AND conname = pairs[i][1])
                                       AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = rel AND conname = pairs[i][2]) THEN
                                        EXECUTE format('ALTER TABLE category_mapping.business_product_category_mappings RENAME CONSTRAINT %I TO %I', pairs[i][1], pairs[i][2]);
                                    END IF;
                                END LOOP;
                            END IF;
                        END $$;""",
                        "CREATE INDEX IF NOT EXISTS ix_bpcm_subcategory ON category_mapping.business_product_category_mappings (business_subcategory_id)",
                        "CREATE INDEX IF NOT EXISTS ix_bpcm_product ON category_mapping.business_product_category_mappings (product_category_id)",
                        "CREATE INDEX IF NOT EXISTS ix_bpcm_approver ON category_mapping.business_product_category_mappings (approved_by_user_id)",
                    ]
                    for _ddl_stmt in _category_mapping_ddl:
                        try:
                            db.session.execute(text(_ddl_stmt))
                            db.session.commit()
                        except Exception as _ddl_err:
                            db.session.rollback()
                            logger.warning(f"⏩ category_mapping DDL skipped ({_ddl_stmt[:60]}...): {_ddl_err}")
                    logger.info("✅ Verified category_mapping.business_product_category_mappings schema & table.")

                break
            except Exception as e:
                db.session.rollback()
                logger.warning(f"⚠️ Database connection attempt {attempt}/{max_retries} failed: {e}")
                if attempt < max_retries:
                    time.sleep(2)
                else:
                    logger.error("❌ Failed to connect to the database. Raising error to abort startup.")
                    raise e
            finally:
                db.session.remove()

        # --- Pre-migration Auto-creation & Seeding ---
        ensure_dmart_sqlite_exists()
        ensure_ddl_schemas_exist(app)
        seed_initial_category_mappings(app)

        try:
            logger.info("🔄 Checking for pending DB migrations...")
            engine = db.engine
            if "postgres" in str(engine.url).lower():
                logger.info("⏩ PostgreSQL database detected: raw MySQL migrations skipped.")
                return
            
            with engine.connect() as conn:
                
                # --- Helper function to check if a table exists ---
                def table_exists(table_name):
                    check = text("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :tname")
                    return conn.execute(check, {"tname": table_name}).scalar() > 0

                # === Rank Analytics Tables Auto-Creation & Seeding ===
                # 1. Top_categories_rank Table
                if not table_exists('Top_categories_rank'):
                    logger.info("🛠️ Creating Top_categories_rank table...")
                    conn.commit()
                    trans = conn.begin()
                    try:
                        conn.execute(text("""
                            CREATE TABLE IF NOT EXISTS `Top_categories_rank` (
                                `id` int(11) NOT NULL AUTO_INCREMENT,
                                `category_name` varchar(255) DEFAULT NULL,
                                `category_rank` int(11) DEFAULT NULL,
                                `business_count` int(11) DEFAULT 0,
                                PRIMARY KEY (`id`),
                                UNIQUE KEY `idx_cat_name` (`category_name`)
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
                        """))
                        trans.commit()
                        logger.info("✅ Top_categories_rank table created successfully.")
                    except Exception as e:
                        logger.error(f"❌ Failed to create Top_categories_rank: {e}")
                        trans.rollback()
                
                # Check and populate Top_categories_rank if empty
                if table_exists('Top_categories_rank'):
                    count_cats = conn.execute(text("SELECT COUNT(*) FROM Top_categories_rank")).scalar() or 0
                    if count_cats == 0:
                        logger.info("🌱 Populating Top_categories_rank initial ranks from category_master and master_table...")
                        conn.commit()
                        trans = conn.begin()
                        try:
                            # Try getting categories from category_master
                            cats = []
                            if table_exists('category_master'):
                                cats_res = conn.execute(text("SELECT DISTINCT category_name FROM category_master WHERE category_name IS NOT NULL AND category_name != ''")).fetchall()
                                cats = [r[0].strip() for r in cats_res]
                            
                            # Fallback to master_table if category_master is empty
                            if not cats and table_exists('master_table'):
                                cats_res = conn.execute(text("SELECT DISTINCT business_category FROM master_table WHERE business_category IS NOT NULL AND business_category != ''")).fetchall()
                                cats = [r[0].strip() for r in cats_res]
                                
                            if cats:
                                # Get counts from master_table
                                counts_dict = {}
                                if table_exists('master_table'):
                                    counts_res = conn.execute(text("""
                                        SELECT business_category, COUNT(1) as cnt
                                        FROM master_table
                                        WHERE business_category IS NOT NULL AND business_category != ''
                                        GROUP BY business_category
                                    """)).fetchall()
                                    counts_dict = {r[0].strip().lower(): r[1] for r in counts_res}
                                    
                                cat_data = [{'name': c, 'count': counts_dict.get(c.lower(), 0)} for c in cats]
                                cat_data.sort(key=lambda x: x['count'], reverse=True)
                                
                                # Assign ranks evenly
                                total_cats = len(cat_data)
                                chunk_size = max(1, total_cats // 4)
                                for idx, item in enumerate(cat_data):
                                    if idx < chunk_size:
                                        rank = 1
                                    elif idx < chunk_size * 2:
                                        rank = 2
                                    elif idx < chunk_size * 3:
                                        rank = 3
                                    else:
                                        rank = 4
                                    conn.execute(text("""
                                        INSERT INTO Top_categories_rank (category_name, category_rank, business_count)
                                        VALUES (:cat, :rank, :bc)
                                        ON DUPLICATE KEY UPDATE category_rank=VALUES(category_rank), business_count=VALUES(business_count)
                                    """), {"cat": item['name'], "rank": rank, "bc": item['count']})
                            trans.commit()
                            logger.info("✅ Top_categories_rank populated successfully.")
                        except Exception as e:
                            logger.error(f"❌ Failed to populate Top_categories_rank: {e}")
                            trans.rollback()

                # 2. Top_cities_rank Table
                if not table_exists('Top_cities_rank'):
                    logger.info("🛠️ Creating Top_cities_rank table...")
                    conn.commit()
                    trans = conn.begin()
                    try:
                        conn.execute(text("""
                            CREATE TABLE IF NOT EXISTS `Top_cities_rank` (
                                `id` int(11) NOT NULL AUTO_INCREMENT,
                                `state_name` varchar(255) DEFAULT NULL,
                                `city_name` varchar(255) DEFAULT NULL,
                                `city_rank` int(11) DEFAULT NULL,
                                `business_count` int(11) DEFAULT 0,
                                PRIMARY KEY (`id`),
                                UNIQUE KEY `idx_state_city` (`state_name`, `city_name`)
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
                        """))
                        trans.commit()
                        logger.info("✅ Top_cities_rank table created successfully.")
                    except Exception as e:
                        logger.error(f"❌ Failed to create Top_cities_rank: {e}")
                        trans.rollback()

                # Check and populate Top_cities_rank if empty
                if table_exists('Top_cities_rank'):
                    count_cities = conn.execute(text("SELECT COUNT(*) FROM Top_cities_rank")).scalar() or 0
                    if count_cities == 0:
                        logger.info("🌱 Populating Top_cities_rank initial ranks from location_master and master_table...")
                        conn.commit()
                        trans = conn.begin()
                        try:
                            # Try getting cities from location_master (level 3 join level 2 states)
                            cities_list = []
                            if table_exists('location_master'):
                                cities_res = conn.execute(text("""
                                    SELECT DISTINCT lm.name AS city_name, ps.name AS state_name
                                    FROM location_master lm
                                    JOIN location_master ps ON lm.parent_id = ps.id
                                    WHERE lm.location_level = 3 AND ps.location_level = 2
                                """)).fetchall()
                                cities_list = [(r.city_name, r.state_name) for r in cities_res]
                            
                            # Fallback to master_table if location_master is empty
                            if not cities_list and table_exists('master_table'):
                                cities_res = conn.execute(text("""
                                    SELECT DISTINCT city, state 
                                    FROM master_table 
                                    WHERE city IS NOT NULL AND city != '' AND state IS NOT NULL AND state != ''
                                """)).fetchall()
                                cities_list = [(r.city, r.state) for r in cities_res]
                                
                            if cities_list:
                                # Get counts from master_table
                                counts_dict = {}
                                if table_exists('master_table'):
                                    counts_res = conn.execute(text("""
                                        SELECT city, COUNT(1) as cnt
                                        FROM master_table
                                        WHERE city IS NOT NULL AND city != ''
                                        GROUP BY city
                                    """)).fetchall()
                                    counts_dict = {r[0].strip().lower(): r[1] for r in counts_res}
                                    
                                city_data = [{'city': c, 'state': s, 'count': counts_dict.get(c.lower(), 0)} for c, s in cities_list]
                                city_data.sort(key=lambda x: x['count'], reverse=True)
                                
                                # Assign ranks evenly (1 to 5)
                                total_cities = len(city_data)
                                chunk_size = max(1, total_cities // 5)
                                for idx, item in enumerate(city_data):
                                    if idx < chunk_size:
                                        rank = 1
                                    elif idx < chunk_size * 2:
                                        rank = 2
                                    elif idx < chunk_size * 3:
                                        rank = 3
                                    elif idx < chunk_size * 4:
                                        rank = 4
                                    else:
                                        rank = 5
                                    conn.execute(text("""
                                        INSERT INTO Top_cities_rank (state_name, city_name, city_rank, business_count)
                                        VALUES (:state, :city, :rank, :bc)
                                        ON DUPLICATE KEY UPDATE city_rank=VALUES(city_rank), business_count=VALUES(business_count)
                                    """), {"state": item['state'], "city": item['city'], "rank": rank, "bc": item['count']})
                            trans.commit()
                            logger.info("✅ Top_cities_rank populated successfully.")
                        except Exception as e:
                            logger.error(f"❌ Failed to populate Top_cities_rank: {e}")
                            trans.rollback()

                # === ISSUE 2: drive_folder_registry Status ENUM Fix ===
                if table_exists('drive_folder_registry'):
                    conn.commit()  # Close the SELECT autobegin transaction
                    trans = conn.begin()
                    try:
                        conn.execute(text("UPDATE drive_folder_registry SET status='DONE' WHERE status IN ('Completed', 'UPDATED', 'Processed')"))
                        conn.execute(text("UPDATE drive_folder_registry SET status='SCANNING' WHERE status IN ('Processing', 'Scanning', 'InProgress')"))
                        conn.execute(text("UPDATE drive_folder_registry SET status='PENDING' WHERE status IN ('Pending', 'New')"))
                        conn.execute(text("UPDATE drive_folder_registry SET status='ERROR' WHERE status IN ('Error', 'Failed')"))
                        
                        conn.execute(text("""
                            ALTER TABLE drive_folder_registry 
                            MODIFY COLUMN status ENUM('PENDING', 'SCANNING', 'DONE', 'ERROR') 
                            DEFAULT 'PENDING'
                        """))
                        logger.info("✅ `drive_folder_registry` status column migrated to ENUM.")
                    except Exception as e:
                        logger.warning(f"⚠️ drive_folder_registry migration skipped: {e}")
                        trans.rollback()
                    else:
                        trans.commit()
                else:
                    logger.warning("⏩ Table `drive_folder_registry` does not exist yet. Skipping ENUM update.")

                # === FIX: Use the actual ingestion table used by robust_gdrive_etl_v2 ===
                TARGET_TABLE = "raw_google_map_drive_data"

                if table_exists(TARGET_TABLE):
                    # Check and Add Missing Columns
                    columns_to_check = [
                        ("full_drive_path", "TEXT"),
                        ("drive_uploaded_time", "DATETIME"),
                        ("source", "VARCHAR(50)"),
                        ("area", "VARCHAR(255)"),
                        ("etl_version", "VARCHAR(20)"),
                        ("processed_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
                        ("task_id", "VARCHAR(255)"),
                        ("file_hash", "VARCHAR(32)"),
                        ("row_signature", "VARCHAR(32)")
                    ]

                    for col_name, col_type in columns_to_check:
                        try:
                            col_check = text(f"""
                                SELECT COUNT(*) FROM information_schema.COLUMNS 
                                WHERE TABLE_SCHEMA = DATABASE() 
                                AND TABLE_NAME = '{TARGET_TABLE}' 
                                AND COLUMN_NAME = '{col_name}'
                            """)
                            if conn.execute(col_check).scalar() == 0:
                                logger.info(f"⚠️ Column `{col_name}` missing. Adding it now...")
                                conn.execute(text(f"ALTER TABLE {TARGET_TABLE} ADD COLUMN {col_name} {col_type}"))
                                logger.info(f"✅ Column `{col_name}` added successfully.")
                        except Exception as e:
                            logger.error(f"❌ Failed to add column `{col_name}`: {e}")

                    # Check and Add Missing Indexes
                    indexes_to_create = [
                        ("idx_row_signature", f"CREATE UNIQUE INDEX idx_row_signature ON {TARGET_TABLE}(row_signature)"),
                        ("idx_city", f"CREATE INDEX idx_city ON {TARGET_TABLE}(city)"),
                        ("idx_state_category", f"CREATE INDEX idx_state_category ON {TARGET_TABLE}(state, category)")
                    ]

                    for name, sql in indexes_to_create:
                        try:
                            check_sql = text(f"""
                                SELECT COUNT(1) IndexIsThere 
                                FROM INFORMATION_SCHEMA.STATISTICS 
                                WHERE table_schema = DATABASE() 
                                AND table_name = '{TARGET_TABLE}' 
                                AND index_name = :idx_name
                            """)
                            if conn.execute(check_sql, {"idx_name": name}).scalar() == 0:
                                conn.execute(text(sql))
                                logger.info(f"✅ Created index: {name}")
                        except Exception as e:
                            logger.error(f"❌ Failed to create index {name}: {e}")
                else:
                    logger.warning(f"⏩ Table `{TARGET_TABLE}` does not exist yet. Skipping column updates.")

                # === product_master and master_table cleaning_status migration ===
                for tbl in ('product_master', 'master_table'):
                    if table_exists(tbl):
                        try:
                            col_check = text(f"SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '{tbl}' AND COLUMN_NAME = 'cleaning_status'")
                            if conn.execute(col_check).scalar() == 0:
                                logger.info(f"⚠️ Column `cleaning_status` missing in `{tbl}`. Adding...")
                                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN cleaning_status VARCHAR(50) DEFAULT 'PENDING'"))
                                logger.info(f"✅ Added `cleaning_status` column to `{tbl}`.")
                        except Exception as e:
                            logger.error(f"❌ Failed to add `cleaning_status` to `{tbl}`: {e}")

                # === ISSUE: raw_clean_google_map_data Upgrades === 
                CLEAN_TABLE = "raw_clean_google_map_data"
                if table_exists(CLEAN_TABLE):
                    clean_cols = [
                        ("signature_hash", "VARCHAR(64)"),
                        ("validation_status", "ENUM('PENDING', 'STRUCTURED', 'INVALID', 'UNSTRUCTURED', 'DUPLICATE', 'MISSING', 'VALID') DEFAULT 'PENDING'"),
                        ("cleaning_status", "ENUM('NOT_STARTED', 'CLEANED') DEFAULT 'NOT_STARTED'"),
                        ("missing_fields", "TEXT"),
                        ("invalid_format_fields", "TEXT"),
                        ("duplicate_reason", "TEXT"),
                        ("processed_at", "DATETIME")
                    ]
                    for col_name, col_type in clean_cols:
                        try:
                            # SQL injection safe in this context since it's hardcoded
                            res = conn.execute(text(f"SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '{CLEAN_TABLE}' AND COLUMN_NAME = '{col_name}'"))
                            if res.scalar() == 0:
                                logger.info(f"⚠️ Column `{col_name}` missing in {CLEAN_TABLE}. Adding...")
                                conn.execute(text(f"ALTER TABLE {CLEAN_TABLE} ADD COLUMN {col_name} {col_type}"))
                        except Exception as e:
                            logger.error(f"❌ Failed to add `{col_name}` to {CLEAN_TABLE}: {e}")
                    
                    # Add sig_hash index if missing
                    try:
                        idx_check = text(f"SELECT COUNT(1) FROM INFORMATION_SCHEMA.STATISTICS WHERE table_schema = DATABASE() AND table_name = '{CLEAN_TABLE}' AND index_name = 'idx_sig_hash'")
                        if conn.execute(idx_check).scalar() == 0:
                            conn.execute(text(f"CREATE INDEX idx_sig_hash ON {CLEAN_TABLE}(signature_hash)"))
                            logger.info(f"✅ Created index: idx_sig_hash on {CLEAN_TABLE}")
                    except Exception as e:
                        logger.error(f"❌ Failed to create signature_hash index: {e}")
                else:
                    logger.warning(f"⏩ Table `{CLEAN_TABLE}` does not exist yet for migration check.")

                # === ISSUE 5: file_registry Missing Columns ===
                if table_exists('file_registry'):
                    columns_to_add = [
                        ("file_hash", "VARCHAR(32)"),
                        ("drive_folder_id", "VARCHAR(255)")
                    ]
                    for col_name, col_type in columns_to_add:
                        try:
                            col_check = text(f"""
                                SELECT COUNT(*) FROM information_schema.COLUMNS
                                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'file_registry' AND COLUMN_NAME = '{col_name}'
                            """)
                            if conn.execute(col_check).scalar() == 0:
                                conn.execute(text(f"ALTER TABLE file_registry ADD COLUMN {col_name} {col_type}"))
                                logger.info(f"✅ Column `{col_name}` added to file_registry.")
                        except Exception as e:
                            logger.error(f"❌ Failed to add `{col_name}` to file_registry: {e}")
                else:
                    logger.warning("⏩ Table `file_registry` does not exist yet. Skipping column update.")

                # === ISSUE 3: Dead Letter Queue Table ===
                try:
                    if not table_exists('etl_dlq'):
                        logger.info("⚠️ Table `etl_dlq` missing. Creating it now...")
                        conn.execute(text("""
                            CREATE TABLE etl_dlq (
                                id INT AUTO_INCREMENT PRIMARY KEY,
                                file_id VARCHAR(255) NOT NULL,
                                file_name VARCHAR(500),
                                error TEXT,
                                task_id VARCHAR(255),
                                retry_count INT DEFAULT 0,
                                failed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                INDEX idx_failed_at (failed_at)
                            )
                        """))
                        logger.info("✅ Table `etl_dlq` created successfully.")
                except Exception as e:
                    logger.error(f"❌ Failed to create `etl_dlq` table: {e}")

                # === ISSUE 6: Validation, Cleaning and Logging Tables ===
                # (These are already wrapped in CREATE TABLE IF NOT EXISTS, so they are safe)
                try:
                    tables_to_create = [
                        ("raw_clean_google_map_data", """
                            CREATE TABLE IF NOT EXISTS raw_clean_google_map_data (
                                id BIGINT AUTO_INCREMENT PRIMARY KEY, raw_id BIGINT UNIQUE NOT NULL,
                                signature_hash VARCHAR(64) NULL,
                                name VARCHAR(500), address TEXT, website TEXT, phone_number VARCHAR(100),
                                reviews_count INT DEFAULT 0, reviews_avg FLOAT DEFAULT 0.00,
                                category VARCHAR(255), subcategory VARCHAR(255), city VARCHAR(255), state VARCHAR(255), area VARCHAR(255),
                                validation_status ENUM('PENDING', 'STRUCTURED', 'INVALID', 'UNSTRUCTURED', 'DUPLICATE', 'MISSING', 'VALID') NOT NULL DEFAULT 'PENDING',
                                cleaning_status ENUM('NOT_STARTED', 'CLEANED') NOT NULL DEFAULT 'NOT_STARTED',
                                missing_fields TEXT, invalid_format_fields TEXT, duplicate_reason TEXT, processed_at DATETIME NULL,
                                created_at DATETIME, UNIQUE INDEX idx_composite_dedup (name(100), phone_number, city(50), address(100)),
                                INDEX idx_sig_hash (signature_hash)
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """),
                        ("data_validation_log", """
                            CREATE TABLE IF NOT EXISTS data_validation_log (
                                id INT AUTO_INCREMENT PRIMARY KEY, total_processed INT, missing_count INT,
                                valid_count INT, duplicate_count INT, cleaned_count INT, last_id BIGINT, timestamp DATETIME
                            );
                        """),
                        ("g_map_master_table", """
                            CREATE TABLE IF NOT EXISTS g_map_master_table (
                                id BIGINT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(500), address TEXT, website TEXT,
                                phone_number VARCHAR(100), reviews_count INT DEFAULT 0, reviews_avg FLOAT DEFAULT 0.00,
                                category VARCHAR(255), subcategory VARCHAR(255), city VARCHAR(255), state VARCHAR(255), area VARCHAR(255),
                                created_at DATETIME, UNIQUE INDEX idx_unique_business (name(100), phone_number, city(50), address(100))
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """)
                    ]
                    for t_name, t_sql in tables_to_create:
                        conn.execute(text(t_sql))
                        logger.info(f"✅ Ensured table `{t_name}` exists.")
                except Exception as e:
                    logger.error(f"❌ Failed to ensure validation tables exist: {e}")

                # === DMart Category Mapping Table and Foreign Key Upgrade ===
                try:
                    # 1. Ensure dmart_categories exists
                    if not table_exists('dmart_categories'):
                        logger.info("⚠️ Table `dmart_categories` missing in MySQL. Creating now...")
                        conn.execute(text("""
                            CREATE TABLE dmart_categories (
                                category_id INT AUTO_INCREMENT PRIMARY KEY,
                                category_name VARCHAR(255) NOT NULL,
                                slug VARCHAR(255) NULL,
                                parent_id INT NULL,
                                category_level INT NULL,
                                category_path VARCHAR(512) NULL,
                                CONSTRAINT fk_categories_parent FOREIGN KEY (parent_id) 
                                    REFERENCES dmart_categories(category_id) ON DELETE SET NULL
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """))
                        logger.info("✅ Table `dmart_categories` created successfully.")
                    else:
                        # Ensure category_path column exists in dmart_categories
                        col_check = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_categories' 
                            AND COLUMN_NAME = 'category_path'
                        """)
                        if conn.execute(col_check).scalar() == 0:
                            logger.info("⚠️ Column `category_path` missing in `dmart_categories`. Adding column...")
                            conn.execute(text("ALTER TABLE dmart_categories ADD COLUMN category_path VARCHAR(512) NULL"))
                            logger.info("✅ Column `category_path` successfully added to `dmart_categories`.")
 
                        # Ensure category_id has AUTO_INCREMENT enabled
                        auto_inc_check = text("""
                            SELECT EXTRA FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_categories' 
                            AND COLUMN_NAME = 'category_id'
                        """)
                        extra = conn.execute(auto_inc_check).scalar()
                        if not extra or 'auto_increment' not in extra.lower():
                            logger.info("⚠️ Column `category_id` in `dmart_categories` does not have AUTO_INCREMENT. Adding it to align with sequential IDs...")
                            try:
                                conn.execute(text("ALTER TABLE dmart_categories MODIFY COLUMN category_id INT AUTO_INCREMENT"))
                                logger.info("✅ Successfully added AUTO_INCREMENT to `category_id`.")
                            except Exception as alter_err:
                                logger.warning(f"Direct AUTO_INCREMENT addition failed: {alter_err}. Attempting with FK drop...")
                                # Drop constraints
                                try:
                                    conn.execute(text("ALTER TABLE dmart_products DROP FOREIGN KEY fk_dmart_products_category"))
                                except Exception:
                                    try:
                                        conn.execute(text("ALTER TABLE dmart_products DROP FOREIGN KEY dmart_products_ibfk_1"))
                                    except Exception:
                                        pass
                                try:
                                    conn.execute(text("ALTER TABLE dmart_categories DROP FOREIGN KEY fk_categories_parent"))
                                except Exception:
                                    try:
                                        conn.execute(text("ALTER TABLE dmart_categories DROP FOREIGN KEY dmart_categories_ibfk_1"))
                                    except Exception:
                                        pass
                                # Alter column
                                conn.execute(text("ALTER TABLE dmart_categories MODIFY COLUMN category_id INT AUTO_INCREMENT"))
                                # Re-add constraints
                                try:
                                    conn.execute(text("""
                                        ALTER TABLE dmart_categories ADD CONSTRAINT fk_categories_parent 
                                        FOREIGN KEY (parent_id) REFERENCES dmart_categories(category_id) ON DELETE SET NULL
                                    """))
                                except Exception as readd_err:
                                    logger.error(f"Failed to restore dmart_categories parent FK: {readd_err}")
                                try:
                                    conn.execute(text("""
                                        ALTER TABLE dmart_products ADD CONSTRAINT fk_dmart_products_category 
                                        FOREIGN KEY (category_id) REFERENCES dmart_categories(category_id) ON DELETE SET NULL
                                    """))
                                except Exception as readd_err:
                                    logger.error(f"Failed to restore dmart_products category FK: {readd_err}")
                                logger.info("✅ Successfully added AUTO_INCREMENT to `category_id` via FK drop fallback.")

                    # 2. Check and Add category_id to dmart_products
                    if table_exists('dmart_products'):
                        col_check = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_products' 
                            AND COLUMN_NAME = 'category_id'
                        """)
                        if conn.execute(col_check).scalar() == 0:
                            logger.info("⚠️ Column `category_id` missing in `dmart_products`. Adding column and Foreign Key constraint...")
                            # Add column
                            conn.execute(text("ALTER TABLE dmart_products ADD COLUMN category_id INT NULL"))
                            # Add Foreign Key Constraint
                            conn.execute(text("""
                                ALTER TABLE dmart_products 
                                ADD CONSTRAINT fk_dmart_products_category 
                                FOREIGN KEY (category_id) REFERENCES dmart_categories(category_id) 
                                ON DELETE SET NULL
                            """))
                            logger.info("✅ Column `category_id` and foreign key constraint successfully migrated on `dmart_products`.")

                        # Ensure ASIN column has a UNIQUE index to prevent duplicates at database level
                        idx_check_asin = text("""
                            SELECT COUNT(1) IndexIsThere 
                            FROM INFORMATION_SCHEMA.STATISTICS 
                            WHERE table_schema = DATABASE() 
                            AND table_name = 'dmart_products' 
                            AND index_name = 'idx_dmart_products_asin'
                        """)
                        if conn.execute(idx_check_asin).scalar() == 0:
                            logger.info("⚠️ Unique index `idx_dmart_products_asin` missing on `dmart_products`. Preparing database constraint...")
                            try:
                                # First, deduplicate existing data (delete older duplicates of the same ASIN, keeping the latest one)
                                logger.info("🧹 Deduplicating existing rows in `dmart_products` based on `ASIN`...")
                                conn.execute(text("""
                                    DELETE p1 FROM dmart_products p1
                                    INNER JOIN dmart_products p2 
                                    ON p1.ASIN = p2.ASIN AND p1.id < p2.id
                                """))
                                logger.info("✅ Table `dmart_products` successfully deduplicated.")
                                
                                # Second, add the UNIQUE index constraint
                                logger.info("🔨 Creating UNIQUE index on `ASIN` column...")
                                conn.execute(text("CREATE UNIQUE INDEX idx_dmart_products_asin ON dmart_products(ASIN)"))
                                logger.info("✅ Unique constraint idx_dmart_products_asin successfully created on `dmart_products`.")
                            except Exception as idx_err:
                                logger.error(f"❌ Failed to create UNIQUE index on ASIN: {idx_err}")

                        # Ensure listPrice column exists in dmart_products
                        col_check_lp = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_products' 
                            AND COLUMN_NAME = 'listPrice'
                        """)
                        if conn.execute(col_check_lp).scalar() == 0:
                            logger.info("⚠️ Column `listPrice` missing in `dmart_products`. Adding column...")
                            conn.execute(text("ALTER TABLE dmart_products ADD COLUMN listPrice VARCHAR(100) NULL"))
                            logger.info("✅ Column `listPrice` successfully added to `dmart_products`.")

                        # Ensure quantity column exists in dmart_products
                        col_check_qty = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_products' 
                            AND COLUMN_NAME = 'quantity'
                        """)
                        if conn.execute(col_check_qty).scalar() == 0:
                            logger.info("⚠️ Column `quantity` missing in `dmart_products`. Adding column...")
                            conn.execute(text("ALTER TABLE dmart_products ADD COLUMN quantity VARCHAR(100) NULL"))
                            logger.info("✅ Column `quantity` successfully added to `dmart_products`.")

                        # Ensure availability column exists in dmart_products
                        col_check_avail = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_products' 
                            AND COLUMN_NAME = 'availability'
                        """)
                        if conn.execute(col_check_avail).scalar() == 0:
                            logger.info("⚠️ Column `availability` missing in `dmart_products`. Adding column...")
                            conn.execute(text("ALTER TABLE dmart_products ADD COLUMN availability INT DEFAULT 1"))
                            logger.info("✅ Column `availability` successfully added to `dmart_products`.")

                        # Ensure scraped_at column exists in dmart_products
                        col_check_sa = text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'dmart_products' 
                            AND COLUMN_NAME = 'scraped_at'
                        """)
                        if conn.execute(col_check_sa).scalar() == 0:
                            logger.info("⚠️ Column `scraped_at` missing in `dmart_products`. Adding column...")
                            conn.execute(text("ALTER TABLE dmart_products ADD COLUMN scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"))
                            logger.info("✅ Column `scraped_at` successfully added to `dmart_products`.")

                        # Drop redundant rating and description columns if present
                        for old_col in ["rating", "Number_of_ratings", "description"]:
                            col_check_old = text(f"""
                                SELECT COUNT(*) FROM information_schema.COLUMNS 
                                WHERE TABLE_SCHEMA = DATABASE() 
                                AND TABLE_NAME = 'dmart_products' 
                                AND COLUMN_NAME = '{old_col}'
                            """)
                            if conn.execute(col_check_old).scalar() > 0:
                                logger.info(f"⚠️ Column `{old_col}` is redundant in `dmart_products`. Dropping column...")
                                conn.execute(text(f"ALTER TABLE dmart_products DROP COLUMN {old_col}"))
                                logger.info(f"✅ Column `{old_col}` successfully dropped from `dmart_products`.")

                    # 3. MySQL dmart_categories seeding is disabled on boot as per User request.
                    # Instead, categories are dynamically saved and synchronized in real-time.
                    pass

                except Exception as dmart_mig_err:
                    conn.rollback()
                    logger.error(f"❌ DMart Category/Product MySQL migration failed: {dmart_mig_err}")

                # === JioMart Category and Product Tables Schema Migration ===
                try:
                    # 1. Ensure jiomart_categories exists
                    if not table_exists('jiomart_categories'):
                        logger.info("⚠️ Table `jiomart_categories` missing in MySQL. Creating now...")
                        conn.execute(text("""
                            CREATE TABLE jiomart_categories (
                                category_id INT AUTO_INCREMENT PRIMARY KEY,
                                category_name VARCHAR(255) NOT NULL,
                                slug VARCHAR(255) NULL,
                                parent_id INT NULL,
                                category_level INT NULL,
                                category_path VARCHAR(512) NULL,
                                CONSTRAINT fk_jiomart_categories_parent FOREIGN KEY (parent_id) 
                                    REFERENCES jiomart_categories(category_id) ON DELETE SET NULL
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """))
                        logger.info("✅ Table `jiomart_categories` created successfully.")

                    # 2. Ensure jiomart_products exists
                    if not table_exists('jiomart_products'):
                        logger.info("⚠️ Table `jiomart_products` missing in MySQL. Creating now...")
                        conn.execute(text("""
                            CREATE TABLE jiomart_products (
                                id INT AUTO_INCREMENT PRIMARY KEY,
                                sku_id VARCHAR(100) NOT NULL,
                                product_name TEXT NULL,
                                brand VARCHAR(255) NULL,
                                price DECIMAL(10, 2) NULL,
                                mrp DECIMAL(10, 2) NULL,
                                quantity VARCHAR(100) NULL,
                                size VARCHAR(100) NULL,
                                category_id INT NULL,
                                product_url TEXT NULL,
                                image_url TEXT NULL,
                                first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                                CONSTRAINT fk_jiomart_products_category FOREIGN KEY (category_id)
                                    REFERENCES jiomart_categories(category_id) ON DELETE SET NULL,
                                UNIQUE INDEX idx_jiomart_products_sku (sku_id)
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """))
                        logger.info("✅ Table `jiomart_products` created successfully.")

                except Exception as jiomart_mig_err:
                    conn.rollback()
                    logger.error(f"❌ JioMart Category/Product MySQL migration failed: {jiomart_mig_err}")

                # === Blinkit Category Mapping Table and Schema Upgrade ===
                try:
                    if table_exists('blinkit_mapping'):
                        # 1. Clean up duplicate categories
                        res = conn.execute(text("SELECT category_id, category_name, parent_id, category_level, full_category_path FROM blinkit_mapping"))
                        rows = res.mappings().fetchall()
                        
                        import re
                        by_name_level = {}
                        for r in rows:
                            if not r["category_name"]:
                                continue
                            norm_name = re.sub(r"\s+", " ", r["category_name"]).strip().lower()
                            level = int(r["category_level"] or 1)
                            key = (norm_name, level)
                            if key not in by_name_level:
                                by_name_level[key] = []
                            by_name_level[key].append(r)
                            
                        dupe_groups = {k: v for k, v in by_name_level.items() if len(v) > 1}
                        if dupe_groups:
                            logger.info(f"🧹 Found {len(dupe_groups)} duplicate groups in blinkit_mapping. Healing duplicates...")
                            id_mapping = {}
                            ids_to_delete = []
                            for (name, level), group in dupe_groups.items():
                                group_sorted = sorted(group, key=lambda x: int(x['category_id']))
                                master = group_sorted[0]
                                master_id = int(master['category_id'])
                                
                                for dupe in group_sorted[1:]:
                                    dupe_id = int(dupe['category_id'])
                                    id_mapping[dupe_id] = master_id
                                    ids_to_delete.append(dupe_id)
                                    
                            # Update child categories parent_id
                            for dupe_id, master_id in id_mapping.items():
                                conn.execute(
                                    text("UPDATE blinkit_mapping SET parent_id = :master_id WHERE parent_id = :dupe_id"),
                                    {"master_id": master_id, "dupe_id": dupe_id}
                                )
                            # Delete duplicate categories
                            for did in ids_to_delete:
                                conn.execute(
                                    text("DELETE FROM blinkit_mapping WHERE category_id = :did"),
                                    {"did": did}
                                )
                            logger.info(f"✅ Deduplicated categories. Deleted {len(ids_to_delete)} duplicate rows.")

                        # 2. Heal remaining orphans (invalid parent_id references)
                        res = conn.execute(text("SELECT category_id, category_name FROM blinkit_mapping WHERE category_level = 1"))
                        l1_cats = res.mappings().fetchall()
                        l1_map = {re.sub(r"\s+", " ", c['category_name']).strip().lower(): int(c['category_id']) for c in l1_cats}
                        l1_variations = {
                            "beauty & personal care": "personal care",
                            "cleaning & household": "cleaning essentials",
                            "pantry staples": "atta, rice & dal",
                            "dairy & breakfast": "dairy, bread & eggs",
                            "ice creams & sweets": "sweet tooth",
                            "paan & hookah": "paan corner",
                            "digital needs": "digital goods",
                            "meat & seafood": "chicken, meat & fish",
                            "vegetables & fruits": "vegetables & fruits",
                        }
                        
                        res = conn.execute(text("SELECT category_id, category_name, parent_id, full_category_path FROM blinkit_mapping WHERE category_level > 1"))
                        children = res.mappings().fetchall()
                        
                        healed_orphans = 0
                        for child in children:
                            child_id = int(child['category_id'])
                            parent_id = int(child['parent_id'] or 0)
                            path = child['full_category_path'] or ""
                            
                            # Check if parent exists
                            p_check = conn.execute(text("SELECT COUNT(*) FROM blinkit_mapping WHERE category_id = :pid"), {"pid": parent_id}).scalar()
                            if p_check == 0:
                                parts = [p.strip() for p in path.split('>') if p.strip()]
                                if len(parts) >= 2:
                                    parent_name = parts[0]
                                    name_lower = re.sub(r"\s+", " ", parent_name).strip().lower()
                                    resolved_parent_id = None
                                    
                                    if name_lower in l1_map:
                                        resolved_parent_id = l1_map[name_lower]
                                    elif name_lower in l1_variations:
                                        var_name = l1_variations[name_lower]
                                        if var_name in l1_map:
                                            resolved_parent_id = l1_map[var_name]
                                            
                                    if resolved_parent_id is not None:
                                        conn.execute(
                                            text("UPDATE blinkit_mapping SET parent_id = :rpid WHERE category_id = :cid"),
                                            {"rpid": resolved_parent_id, "cid": child_id}
                                        )
                                        healed_orphans += 1
                        if healed_orphans > 0:
                            logger.info(f"✅ Healed {healed_orphans} orphaned category mappings.")

                        # 3. Enforce category_id as PRIMARY KEY in blinkit_mapping
                        pk_check = conn.execute(text("""
                            SELECT COUNT(*) 
                            FROM information_schema.TABLE_CONSTRAINTS 
                            WHERE CONSTRAINT_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'blinkit_mapping' 
                            AND CONSTRAINT_TYPE = 'PRIMARY KEY'
                        """)).scalar()
                        if pk_check == 0:
                            logger.info("⚠️ Enforcing `category_id` as PRIMARY KEY on `blinkit_mapping`...")
                            conn.execute(text("ALTER TABLE blinkit_mapping MODIFY COLUMN category_id BIGINT NOT NULL"))
                            conn.execute(text("ALTER TABLE blinkit_mapping ADD PRIMARY KEY (category_id)"))
                            logger.info("✅ `category_id` successfully set as PRIMARY KEY on `blinkit_mapping`.")

                    # 4. Check and add category_id to blinkit table
                    if table_exists('blinkit'):
                        col_check = conn.execute(text("""
                            SELECT COUNT(*) FROM information_schema.COLUMNS 
                            WHERE TABLE_SCHEMA = DATABASE() 
                            AND TABLE_NAME = 'blinkit' 
                            AND COLUMN_NAME = 'category_id'
                        """)).scalar()
                        if col_check == 0:
                            logger.info("⚠️ Column `category_id` missing in `blinkit` table. Adding column and Foreign Key constraint...")
                            conn.execute(text("ALTER TABLE blinkit ADD COLUMN category_id BIGINT NULL"))
                            
                            # Add Foreign Key referencing blinkit_mapping
                            if table_exists('blinkit_mapping'):
                                conn.execute(text("""
                                    ALTER TABLE blinkit 
                                    ADD CONSTRAINT fk_blinkit_category 
                                    FOREIGN KEY (category_id) REFERENCES blinkit_mapping(category_id) 
                                    ON DELETE SET NULL
                                """))
                            logger.info("✅ Column `category_id` and foreign key constraint successfully migrated on `blinkit`.")

                        # 5. Populate category_id on existing products where category_id is NULL
                        null_check = conn.execute(text("SELECT COUNT(*) FROM blinkit WHERE category_id IS NULL")).scalar()
                        if null_check > 0:
                            logger.info(f"🧹 Backfilling `category_id` for {null_check} products in `blinkit` table...")
                            
                            # Try to match sub_category name first
                            conn.execute(text("""
                                UPDATE blinkit b
                                JOIN blinkit_mapping bm ON LOWER(TRIM(bm.category_name)) = LOWER(TRIM(b.sub_category))
                                SET b.category_id = bm.category_id
                                WHERE b.category_id IS NULL
                            """))
                            
                            # Fallback to category name
                            conn.execute(text("""
                                UPDATE blinkit b
                                JOIN blinkit_mapping bm ON LOWER(TRIM(bm.category_name)) = LOWER(TRIM(b.category))
                                SET b.category_id = bm.category_id
                                WHERE b.category_id IS NULL
                            """))
                            
                            updated_null_check = conn.execute(text("SELECT COUNT(*) FROM blinkit WHERE category_id IS NULL")).scalar()
                            logger.info(f"✅ Backfill complete. Remaining unmapped products: {updated_null_check}")

                except Exception as blinkit_mig_err:
                    conn.rollback()
                    logger.error(f"❌ Blinkit Category/Product MySQL migration failed: {blinkit_mig_err}")

                # === Scraper Tasks Table Migrations ===
                try:
                    if table_exists('scraper_tasks'):
                        scraper_tasks_cols = [
                            ("query", "VARCHAR(255) NULL"),
                            ("total_leads", "INT DEFAULT 0"),
                            ("location", "VARCHAR(255) NULL"),
                            ("status", "VARCHAR(255) DEFAULT 'PENDING'"),
                            ("progress", "INT DEFAULT 0"),
                            ("last_index", "INT DEFAULT 0"),
                            ("should_stop", "TINYINT(1) DEFAULT 0"),
                            ("error_message", "TEXT NULL"),
                            ("created_at", "DATETIME NULL")
                        ]
                        for col_name, col_type in scraper_tasks_cols:
                            try:
                                col_check = text(f"""
                                    SELECT COUNT(*) FROM information_schema.COLUMNS 
                                    WHERE TABLE_SCHEMA = DATABASE() 
                                    AND TABLE_NAME = 'scraper_tasks' 
                                    AND COLUMN_NAME = '{col_name}'
                                """)
                                if conn.execute(col_check).scalar() == 0:
                                    logger.info(f"⚠️ Column `{col_name}` missing in `scraper_tasks`. Adding column...")
                                    conn.execute(text(f"ALTER TABLE scraper_tasks ADD COLUMN {col_name} {col_type}"))
                                    logger.info(f"✅ Column `{col_name}` successfully added to `scraper_tasks`.")
                            except Exception as col_err:
                                logger.error(f"❌ Failed to add `{col_name}` to `scraper_tasks`: {col_err}")

                        # Ensure status column is VARCHAR(255) to support long progress status strings
                        try:
                            status_len_check = text("""
                                SELECT CHARACTER_MAXIMUM_LENGTH FROM information_schema.COLUMNS 
                                WHERE TABLE_SCHEMA = DATABASE() 
                                AND TABLE_NAME = 'scraper_tasks' 
                                AND COLUMN_NAME = 'status'
                            """)
                            max_len = conn.execute(status_len_check).scalar()
                            if max_len is not None and max_len < 255:
                                logger.info("⚠️ Column `status` in `scraper_tasks` is too short. Upgrading to VARCHAR(255)...")
                                conn.execute(text("ALTER TABLE scraper_tasks MODIFY COLUMN status VARCHAR(255) DEFAULT 'PENDING'"))
                                logger.info("✅ Column `status` successfully modified to VARCHAR(255).")
                        except Exception as status_err:
                            logger.error(f"❌ Failed to upgrade `status` column in `scraper_tasks`: {status_err}")
                except Exception as scraper_task_mig_err:
                    logger.error(f"❌ Scraper Tasks MySQL migration failed: {scraper_task_mig_err}")

                # === unmatched_data_review Context Columns Migration ===
                if table_exists('unmatched_data_review'):
                    columns_to_add = [
                        ("table_name", "VARCHAR(100) NULL"),
                        ("row_id", "INT NULL"),
                        ("row_data", "LONGTEXT NULL")
                    ]
                    for col_name, col_type in columns_to_add:
                        try:
                            col_check = text(f"""
                                SELECT COUNT(*) FROM information_schema.COLUMNS
                                WHERE TABLE_SCHEMA = DATABASE() 
                                AND TABLE_NAME = 'unmatched_data_review' 
                                AND COLUMN_NAME = '{col_name}'
                            """)
                            if conn.execute(col_check).scalar() == 0:
                                logger.info(f"⚠️ Column `{col_name}` missing in `unmatched_data_review`. Adding column...")
                                conn.execute(text(f"ALTER TABLE unmatched_data_review ADD COLUMN {col_name} {col_type}"))
                                logger.info(f"✅ Column `{col_name}` successfully added to `unmatched_data_review`.")
                        except Exception as col_err:
                            logger.error(f"❌ Failed to add `{col_name}` to `unmatched_data_review`: {col_err}")
                else:
                    logger.warning("⏩ Table `unmatched_data_review` does not exist yet. Skipping column updates.")

            print("[Migrations] DB Migrations check complete.")
            
        except Exception as e:
            logger.error(f"❌ Critical Migration Error: {e}")