import os
from dotenv import load_dotenv
from datetime import timedelta
import urllib.parse  # Added for password encoding

_env_path = os.path.join(os.path.dirname(__file__), '.env')
load_dotenv(_env_path, override=False)
class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "supersecretkey")  

    # --- Database configuration (FIXED for special characters and drivers) ---
    _explicit_db_uri = os.getenv('DATABASE_URL') or os.getenv('SQLALCHEMY_DATABASE_URI')
    DB_USER = os.getenv('DB_USER')
    # Use unquote first then quote_plus to safely handle raw '@' and pre-encoded '%40'
    DB_PASSWORD = urllib.parse.quote_plus(urllib.parse.unquote(os.getenv('DB_PASSWORD', '')))
    DB_HOST = os.getenv('DB_HOST')
    DB_PORT = os.getenv('DB_PORT', '3306')
    DB_NAME = os.getenv('DB_NAME')

    if _explicit_db_uri:
        if _explicit_db_uri.startswith('postgresql://'):
            _explicit_db_uri = _explicit_db_uri.replace('postgresql://', 'postgresql+psycopg2://', 1)
        SQLALCHEMY_DATABASE_URI = _explicit_db_uri
    elif str(DB_PORT) in ('5432', '5433', '15432') or 'postgres' in os.getenv('DB_DRIVER', '').lower() or os.getenv('DB_TYPE') == 'postgresql':
        _ssl_suffix = '?sslmode=disable' if 'sslmode=disable' in os.getenv('DB_PARAMS', '') or os.getenv('DB_SSLMODE') == 'disable' else ''
        SQLALCHEMY_DATABASE_URI = (
            f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}{_ssl_suffix}"
        )
    else:
        SQLALCHEMY_DATABASE_URI = (
            f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
        )

    # Determine connection engine options based on dialect
    if 'postgres' in SQLALCHEMY_DATABASE_URI.lower():
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_size": 20,
            "max_overflow": 10,
            "pool_recycle": 280,
            "pool_pre_ping": True,
            "connect_args": {
                "connect_timeout": 60
            }
        }
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_size": 20,
            "max_overflow": 10,
            "pool_recycle": 280,
            "pool_pre_ping": True,
            "connect_args": {
                "connect_timeout": 60,
                "read_timeout": 300,
                "write_timeout": 300,
                "ssl": {"ssl_disabled": True}
            }
        }

    
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    
    # --- JWT CONFIGURATION ---
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
    if not JWT_SECRET_KEY:
        raise ValueError("JWT_SECRET_KEY must be set in .env file")
    
    # 1. Store token in headers and cookies
    JWT_TOKEN_LOCATION = ['headers', 'cookies']

    # 2. Set to False for local development (allow cookies over HTTP)
    JWT_COOKIE_SECURE = False
    # 2. Set to True because your live site uses HTTPS (auto-detects and disables on local runs)
    JWT_COOKIE_SECURE = os.getenv("JWT_COOKIE_SECURE", "False" if os.getenv("DB_HOST") in ("localhost", "127.0.0.1") else "True").lower() == "true" 

    # 3. Disable CSRF for now
    JWT_COOKIE_CSRF_PROTECT = False

    # 4. Session Timeout: 30 DAYS
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(days=30) 

    # Mail configuration
    MAIL_SERVER = 'smtp.gmail.com'
    MAIL_PORT = 587
    MAIL_USE_TLS = True
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")

    # Add ETL/Google Drive/Batch config for Celery tasks
    SERVICE_ACCOUNT_FILE = os.getenv(
        "SERVICE_ACCOUNT_FILE",
        os.path.join(os.getcwd(), "model", "honey-bee-digital-d96daf6e6faf.json")
    )
    # Define a single source for the database URI to avoid confusion and errors
    DATABASE_URI = SQLALCHEMY_DATABASE_URI
    MAX_FILE_SIZE_MB = int(os.getenv("MAX_FILE_SIZE_MB", "100"))
    ETL_VERSION = os.getenv("ETL_VERSION", "2.0.0")
    BATCH_SIZE = int(os.getenv("BATCH_SIZE", "2000"))

    # Explicit existing user IDs allowed to approve BG-1.11 mappings; deny by default.
    MAPPING_APPROVER_IDS = os.getenv('MAPPING_APPROVER_IDS', '1,2,3,4')
    MAPPING_ADMIN_IDS = os.getenv('MAPPING_ADMIN_IDS', '1,2,3,4')
    MAPPING_POSTGRES_ASSOCIATIONS_ENABLED = os.getenv('MAPPING_POSTGRES_ASSOCIATIONS_ENABLED', 'true').lower() == 'true'
    MAPPING_DEPLOYMENT_ENV = os.getenv('MAPPING_DEPLOYMENT_ENV', 'staging')
    MAPPING_POSTGRES_DATABASE = os.getenv('MAPPING_POSTGRES_DATABASE', '')
    # Provisional junction storage is opt-in and additionally restricted to SQLite.
    MAPPING_LOCAL_ASSOCIATIONS_ENABLED = os.getenv('MAPPING_LOCAL_ASSOCIATIONS_ENABLED', 'false').lower() == 'true'

    # Web and workers must mount the same directory. No client-supplied paths.
    INGESTION_UPLOAD_DIR = os.getenv('INGESTION_UPLOAD_DIR')
    INGESTION_MAX_UPLOAD_BYTES = int(os.getenv('INGESTION_MAX_UPLOAD_BYTES', str(100 * 1024 * 1024)))
    INGESTION_CHUNK_SIZE = min(int(os.getenv('INGESTION_CHUNK_SIZE', '2500')), 2500)
    INGESTION_CHUNK_COOLDOWN = float(os.getenv('INGESTION_CHUNK_COOLDOWN', '0.25'))
    SCHEDULER_OPERATOR_IDS = os.getenv('SCHEDULER_OPERATOR_IDS', '')
    PIPELINE_STAGE_SOURCES = os.getenv('PIPELINE_STAGE_SOURCES')
    PIPELINE_QUERY_TIMEOUT_MS = int(os.getenv('PIPELINE_QUERY_TIMEOUT_MS', '2000'))

    # Shared commerce controls. No live schedule is enabled by default.
    HBD_COMMERCE_ENABLED = os.getenv('HBD_COMMERCE_ENABLED', 'false')
    CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL')
    HBD_COMMERCE_DATABASE = os.getenv('HBD_COMMERCE_DATABASE', 'testpostgrey')
    HBD_COMMERCE_SOURCE_TABLES = os.getenv('HBD_COMMERCE_SOURCE_TABLES', '{}')
    HBD_COMMERCE_TASK_SCHEMA = os.getenv('HBD_COMMERCE_TASK_SCHEMA', 'public')
    HBD_COMMERCE_MAX_PARALLEL = int(os.getenv('HBD_COMMERCE_MAX_PARALLEL', '1'))
    HBD_COMMERCE_RUNTIME_SECONDS = int(os.getenv('HBD_COMMERCE_RUNTIME_SECONDS', '7200'))
    HBD_COMMERCE_IDLE_SECONDS = int(os.getenv('HBD_COMMERCE_IDLE_SECONDS', '900'))
    HBD_COMMERCE_QUEUE_SECONDS = int(os.getenv('HBD_COMMERCE_QUEUE_SECONDS', '64800'))
    HBD_COMMERCE_STOP_GRACE_SECONDS = int(os.getenv('HBD_COMMERCE_STOP_GRACE_SECONDS', '30'))
    HBD_COMMERCE_STATE_DIR = os.getenv('HBD_COMMERCE_STATE_DIR')
    HBD_COMMERCE_LOG_DIR = os.getenv('HBD_COMMERCE_LOG_DIR')

# Instantiate config for import convenience
config = Config()
