import os
import sys
from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_jwt_extended import verify_jwt_in_request
from dotenv import load_dotenv

from config import Config
from extensions import db, jwt, cors, mail, migrate

# --- Import Models ---
from model.user import User
from model.scraper_task import ScraperTask
from model.googlemap_data import GoogleMapData 
from model.item_csv_model import ItemData
from model.master_table_model import MasterTable
from model.upload_master_reports_model import UploadReport
from model.listing_master import ListingMaster
from model.uncleaned_listing_master import UncleanedListingMaster
from model.uncleaned_product_master import UncleanedProductMaster
from model.heyplaces import HeyPlaces
from model.location_master import LocationMaster 

# Existing Models
from model.asklaila import Asklaila
from model.atm import ATM
from model.bank import Bank
from model.college_dunia import CollegeDunia
from model.justdial import JustDial
from model.magicpin import MagicPin
from model.nearbuy import NearBuy
from model.pinda import Pinda
from model.post_office import PostOffice
from model.schoolgis import SchoolGIS
from model.shiksha import Shiksha
from model.yellow_pages import YellowPages
from model.google_map_scrape import GoogleMapScrape
from model.robust_gdrive_etl_v2 import start_background_etl
from model.unmatched_data_review import UnmatchedDataReview
from model.data_cleaning_log import DataCleaningLog
from model.duplicate_records_review import DuplicateRecordsReview

# --- Product Models ---
from model.product_model.amazon_product import AmazonProduct 
from model.product_model.bigbasket_product_model import BigBasket
from model.product_model.additional_products import (
    Blinkit,
    DMartCategory,
    DMart,
    JioMart,
    Flipkart,
    IndiaMart,
    Vivo,
    Zepto,
    JioMartCategory,
    JioMartProduct
)

# --- Other Models ---
from model.raw_data_model import RawGoogleMap

# --- Dynamic Categories Mapping Master Models ---
from model.master_category import MasterCategory
from model.platform_category_mapping import PlatformCategoryMapping
from model.category_mapping_history import CategoryMappingHistory
from model.category_mapping_platforms import CategoryMappingPlatform
from model.category_mapping_synonyms import CategoryMappingSynonym

# --- Import Blueprints ---
from routes.auth_route import auth_bp
from routes.scraper_routes import scraper_bp
from routes.amazon_routes import amazon_api_bp
from routes.dmart_routes import dmart_api_bp
from routes.jiomart_routes import jiomart_api_bp
from routes.bigbasket_routes import bigbasket_api_bp
from routes.zepto_routes import zepto_api_bp
from routes.googlemap import googlemap_bp 
from routes.flipkart_routes import flipkart_api_bp 
from routes.indiamart_scraper_routes import indiamart_scraper_bp
from routes.master_table import master_table_bp
from routes.upload_product_csv import product_csv_bp
from routes.upload_item_csv import item_csv_bp



# Listing & Product Blueprints
from routes.items_data import item_bp
from routes.item_csv_download import item_csv_bp as item_csv_download_bp
from routes.item_duplicate import item_duplicate_bp
from routes.upload_others_csv import upload_others_csv_bp
from routes.listing_master_route import listing_master_bp
from routes.location_master_route import location_master_bp 

# Sub-folder listing routes
from routes.listing_routes.upload_asklaila_route import asklaila_bp
from routes.listing_routes.upload_atm_route import atm_bp
from routes.listing_routes.upload_bank_route import bank_bp
from routes.listing_routes.upload_college_dunia_route import college_dunia_bp
from routes.listing_routes.upload_freelisting_route import freelisting_bp
from routes.listing_routes.upload_google_map_route import google_map_bp as gmap_upload_bp
from routes.listing_routes.upload_google_map_scrape_route import google_map_scrape_bp
from routes.listing_routes.upload_heyplaces_route import heyplaces_bp
from routes.listing_routes.upload_justdial_route import justdial_bp
from routes.listing_routes.upload_magicpin_route import magicpin_bp
from routes.listing_routes.upload_nearbuy_route import nearbuy_bp
from routes.listing_routes.upload_pinda_route import pinda_bp
from routes.listing_routes.upload_post_office_route import post_office_bp
from routes.listing_routes.upload_schoolgis_route import schoolgis_bp
from routes.listing_routes.upload_shiksha_route import shiksha_bp
from routes.listing_routes.upload_yellow_pages_route import yellow_pages_bp

# Product sub-routes
from routes.product_routes.upload_amazon_products_route import amazon_bp as amazon_upload_bp
from routes.product_routes.upload_vivo_route import vivo_bp
from routes.product_routes.upload_big_basket_route import bigbasket_bp
from routes.product_routes.upload_blinkit_route import blinkit_bp
from routes.product_routes.upload_dmart_route import dmart_bp
from routes.product_routes.upload_flipkart_products_route import flipkart_bp
from routes.product_routes.upload_india_mart_route import indiamart_bp
from routes.product_routes.upload_jio_mart_route import jiomart_bp
from routes.product_routes.upload_zepto_route import zepto_bp
from routes.product_master_route import product_master_bp
from routes.blinkit_scraper_routes import blinkit_scraper_bp
# New Dashboard Blueprints
from routes.gdrive_etl_routes.validation_dashboard import validation_dashboard_bp
from routes.gdrive_etl_routes.dashboard_stats import dashboard_bp
from routes.report_aggregate_routes import report_aggregate_bp
from routes.unmatched_data_routes import unmatched_data_bp
from routes.listing_upload_routes import listing_upload_bp
from routes.product_report_routes import product_report_bp
from routes.data_cleaning_routes import data_cleaning_bp
from routes.category_mapping_routes import category_mapping_bp
from routes.category_coverage_routes import category_coverage_bp
from routes.mapping_routes import mapping_bp
from routes.master_category_routes import master_category_bp
from routes.dynamic_tier_routes import dynamic_tier_bp
from routes.data_enrichment_routes import data_enrichment_bp
from routes.hbd_reports_routes import hbd_reports_bp
from routes.hbd_cha_alignment_routes import hbd_cha_alignment_bp
from routes.ingestion_routes import ingestion_bp
from routes.commerce_routes import commerce_bp
from routes.sync_control_routes import sync_control_bp
from routes.readiness_matrix_routes import readiness_matrix_bp
from routes.location_audit_routes import location_audit_bp

# --- Initialize App ---
load_dotenv(override=True)
app = Flask(__name__)
app.config.from_object(Config)

if "postgres" in str(app.config.get("SQLALCHEMY_DATABASE_URI") or "").lower() and not app.config.get("PIPELINE_STAGE_SOURCES"):
    app.config["PIPELINE_STAGE_SOURCES"] = {
        "raw_ingest": {"schema": "public", "table": "raw_clean_google_map_data"},
        "tier1_clean": {"schema": "public", "table": "tier1_master_clean"},
        "geo_mapped": {"schema": "gold_mart", "table": "listing_master", "column": "location_status", "equals": "LOC_VERIFIED_COMPLETE"},
        "catalog_mapped": {"schema": "gold_mart", "table": "listing_master", "column": "cha_category_id", "not_null": True},
        "live_ready": {"schema": "gold_mart", "table": "listing_master", "column": "readiness_status", "equals": "SYNC_READY_FULL"},
    }
    app.config.setdefault("PIPELINE_QUERY_TIMEOUT_MS", 8000)

# Init extensions
db.init_app(app)
migrate.init_app(app, db)

# Register global SQLAlchemy query translation event listener for PostgreSQL compatibility
from sqlalchemy import event
with app.app_context():
    @event.listens_for(db.engine, "before_cursor_execute", retval=True)
    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        dialect = db.engine.dialect.name
        if dialect == 'postgresql':
            # Translate MySQL backticks to double quotes for PG compatibility
            statement = statement.replace("`", '"')
            
            # Replace MySQL specific date/time intervals
            statement = statement.replace("INTERVAL 7 DAY", "INTERVAL '7 days'")
            statement = statement.replace("INTERVAL 30 DAY", "INTERVAL '30 days'")
            
            # Translate MySQL SHOW TABLES queries to PG catalog queries
            import re
            if "SHOW TABLES LIKE" in statement:
                match = re.search(r"SHOW TABLES LIKE '([^']+)'", statement)
                if match:
                    tbl = match.group(1)
                    statement = f"SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename = '{tbl}'"
            elif "SHOW TABLES" in statement:
                statement = "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                
            # Translate MySQL DESCRIBE table to PG information_schema queries
            if "DESCRIBE" in statement:
                match = re.search(r'DESCRIBE\s+"?(\w+)"?', statement, re.IGNORECASE)
                if match:
                    tbl = match.group(1)
                    statement = f"SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = '{tbl}'"
            
            # Translate MySQL SHOW COLUMNS FROM table to PG information_schema queries
            if "SHOW COLUMNS FROM" in statement:
                match = re.search(r'SHOW COLUMNS FROM\s+"?(\w+)"?', statement, re.IGNORECASE)
                if match:
                    tbl = match.group(1)
                    statement = f"SELECT column_name AS Field FROM information_schema.columns WHERE table_schema = 'public' AND table_name = '{tbl}'"
            
            # Quote capitalized tables to preserve case-sensitivity (with self-healing to prevent double double-quoting)
            statement = statement.replace('""Location_Master_India""', '"Location_Master_India"')
            if "Location_Master_India" in statement and '"Location_Master_India"' not in statement:
                statement = statement.replace("Location_Master_India", '"Location_Master_India"')
            
            # Translate MySQL INSERT IGNORE to PG ON CONFLICT DO NOTHING
            if "INSERT IGNORE INTO" in statement or "insert ignore into" in statement:
                # Replace INSERT IGNORE with INSERT INTO
                statement = re.sub(r"(?i)INSERT IGNORE INTO", "INSERT INTO", statement)
                # Append ON CONFLICT DO NOTHING if not present
                if "ON CONFLICT" not in statement:
                    statement += " ON CONFLICT DO NOTHING"
            
            # Safely bypass MySQL-specific foreign key checks
            if "FOREIGN_KEY_CHECKS" in statement:
                statement = "SELECT 1"
                
            # Translate MySQL UPDATE INNER JOIN queries to PostgreSQL UPDATE FROM syntax
            if "UPDATE unmatched_data_review" in statement or 'UPDATE "unmatched_data_review"' in statement:
                if "INNER JOIN master_table" in statement or 'INNER JOIN "master_table"' in statement:
                    statement = """
                        UPDATE unmatched_data_review u
                        SET correction_status = 'corrected'
                        FROM master_table m
                        WHERE u.row_id = m.id
                          AND u.correction_status = 'pending'
                          AND u.table_name = 'master_table'
                          AND u.row_id IS NOT NULL
                    """
                elif "INNER JOIN product_master" in statement or 'INNER JOIN "product_master"' in statement:
                    statement = """
                        UPDATE unmatched_data_review u
                        SET correction_status = 'corrected'
                        FROM product_master p
                        WHERE u.row_id = p.id
                          AND u.correction_status = 'pending'
                          AND u.table_name = 'product_master'
                          AND u.row_id IS NOT NULL
                    """
            
            # Replace HAVING aggregation aliases with standard aggregate filters
            statement = statement.replace("HAVING cnt > 1", "HAVING COUNT(*) > 1")
            
            # Type-agnostic comparisons for active/availability flags to prevent boolean/integer mismatches
            statement = statement.replace("is_active = 1", "is_active::text IN ('1', 'true')")
            statement = statement.replace("is_active = 0", "is_active::text IN ('0', 'false')")
            statement = statement.replace("is_active = '1'", "is_active::text IN ('1', 'true')")
            statement = statement.replace("is_active = '0'", "is_active::text IN ('0', 'false')")
            
            statement = statement.replace("availability = 1", "availability::text IN ('1', 'true')")
            statement = statement.replace("availability = 0", "availability::text IN ('0', 'false')")
            statement = statement.replace("availability = '1'", "availability::text IN ('1', 'true')")
            statement = statement.replace("availability = '0'", "availability::text IN ('0', 'false')")
            
            # Remove MySQL-specific collation directives completely (including unicode and general)
            statement = re.sub(r'COLLATE\s+\w+', '', statement, flags=re.IGNORECASE)
            
        return statement, parameters

jwt.init_app(app)
cors.init_app(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True) 
mail.init_app(app)

# Database connection check and tables initialization moved to run_pending_migrations() / main block to prevent import-time deadlocks
  
    # Database migrations moved to entrypoint.sh in production and __main__ block for local run

# --- GLOBAL JWT PROTECTION ---
PUBLIC_ROUTES = [
    "/",
    "/auth/sign-in",
    "/api/scrape",
    "/api/auth/signup",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/forgot-password",
    "/api/auth/verify-otp",
    "/api/auth/reset-password",
    "/health",
    "/api/health",
    "/master_table/list",
    "/master-dashboard-stats",
    "/atm/fetch-data",
    "/bank/fetch-data",
    "/asklaila/fetch-data",
    "/college-dunia/fetch-data",
    "/google-map/fetch-data",
    "/listing-master",
    "/complete-data",
    "/heyplaces/fetch-data",
    "/justdial/fetch-data",
    "/magicpin/fetch-data",
    "/nearbuy/fetch-data",
    "/pinda/fetch-data",
    "/post-office/fetch-data",
    "/schoolgis/fetch-data",
    "/shiksha/fetch-data",
    "/yellow-pages/fetch-data",
    "/google-map-scrape/fetch-data",
    "/amazon/fetch-data",
    "/big-basket/fetch-data",
    "/location-master/fetch-data",
    "/validation/dashboard",
    "/api/product-master/fetch-data",
    "/api/report/aggregate",
    "/api/report/health",
    "/api/googlemap_data",
    "/api/unmatched/counts",
    "/api/unmatched/list",
    "/api/unmatched/fix",
    "/api/unmatched/add-to-location-master",
    "/api/listing-upload",
    "/api/listing-upload/history",
    "/api/listing-upload/pending",
    "/api/product-report/top-products",
    "/api/product-report/dmart/data",
    "/api/product-report/indiamart/data",
    "/api/product-report/bigbasket/data",
    "/api/product-report/zepto/data",
    "/api/product-report/blinkit/data",
    "/api/product-report/amazon/data",
    "/api/product-report/mapping/blinkit",
    "/api/product-report/mapping/bigbasket",
    "/api/product-report/mapping/dmart",
    "/api/product-report/mapping/indiamart",
    "/api/product-report/mapping/zepto",
    "/api/scrape_dmart",
    "/api/scrape_jiomart",
    "/api/jiomart/recent_products",
    "/api/scrape_amazon",
    "/api/scrape_flipkart",
    "/api/scraper/zepto/start",
    "/api/scraper/zepto/stop",
    "/api/scraper/zepto/status",
    "/api/scraper/zepto/logs",
    "/api/scraper/zepto/history",
    "/api/scraper/zepto/db-stats",
    "/api/scrape_bigbasket",
    "/api/scrape_bigbasket/tasks",
    "/api/scrape_bigbasket/preview",
    "/api/scrape_bigbasket/merge",
    "/api/scrape_blinkit",
    "/api/scrape_blinkit/status",
    "/api/scrape_blinkit/history",
    "/api/scrape_blinkit/stop",
    "/api/scrape_blinkit/db-stats",
    "/api/scrape_blinkit/categories",
    "/api/scrape_blinkit/mapping",
    "/api/master-categories",
    "/api/category-mapping",
    "/api/category-mapping/stats",
    "/api/category-mapping/pending",
    "/api/category-mapping/sync",
    "/api/category-mapping/history",
    "/api/category-mapping/settings/platforms",
    "/api/category-mapping/settings/synonyms",
    "/api/scrape_zepto",
    "/api/scrape_indiamart",
]

@app.before_request
def protect_all_routes():
    if request.method == "OPTIONS":
        return jsonify({"message": "CORS preflight successful"}), 200

    normalized_path = request.path.rstrip('/')
    # Explicit bypass for BigBasket scraping endpoint to allow scraper-triggering
    # requests without requiring a JWT cookie (they run background jobs).
    if request.path.startswith('/api/scrape_bigbasket'):
        return None
    public_paths = [route.rstrip('/') for route in PUBLIC_ROUTES]

    # Bypass for whitelist, fetch-data routes, or listing-upload / product-report / source- / tasks / master-categories / category-mapping prefixes
    if (
        normalized_path in public_paths
        or normalized_path.endswith('/fetch-data')
        or normalized_path.startswith('/api/scrape_bigbasket')
        or normalized_path.startswith('/api/scrape_indiamart')
        or normalized_path.startswith('/api/scrape_flipkart')
        or normalized_path.startswith('/api/listing-upload')
        or normalized_path.startswith('/api/product-report')
        or normalized_path.startswith('/api/report/source-')
        or normalized_path.startswith('/api/tasks')
        or normalized_path.startswith('/api/scrape_blinkit')
        or normalized_path.startswith('/api/master-categories')
        or normalized_path.startswith('/api/category-mapping')
        or normalized_path.startswith('/api/category-coverage')
        or normalized_path.startswith('/api/mapping')
        or normalized_path.startswith('/api/cleaning')
        or normalized_path.startswith('/api/tiers')
        or (
            normalized_path.startswith('/api/sync-control')
            and (
                request.method == 'GET'
                or app.config.get('TESTING')
                or os.getenv('SYNC_ALLOW_LOCAL_BYPASS', 'false').lower() == 'true'
            )
        )
        or normalized_path.startswith('/api/readiness-matrix')
        or normalized_path.startswith('/api/location-audit')
        or normalized_path.startswith('/api/location-master')
    ):
        return None

    try:
        verify_jwt_in_request()
    except Exception as e:
        try:
            print(f"❌ JWT REJECTED for {request.path}: {str(e)}")
        except UnicodeEncodeError:
            print(f"[ERROR] JWT REJECTED for {request.path}: {str(e)}")
        return jsonify({"message": "Missing or invalid token", "error": str(e)}), 401

# --- Register Blueprints ---
# As requested, we follow the working file's lead: no manual '/api' addition here 
# if Nginx handles it.
from services.scrapers.zepto.controller import zepto_scraper_bp
app.register_blueprint(zepto_scraper_bp, url_prefix="/api")

app.register_blueprint(auth_bp, url_prefix="/api/auth")
app.register_blueprint(scraper_bp, url_prefix="/api")
app.register_blueprint(amazon_api_bp, url_prefix="/api")
app.register_blueprint(dmart_api_bp, url_prefix="/api")
app.register_blueprint(jiomart_api_bp, url_prefix="/api")
app.register_blueprint(bigbasket_api_bp, url_prefix="/api")
app.register_blueprint(googlemap_bp, url_prefix='/api')
app.register_blueprint(flipkart_api_bp, url_prefix="/api")
app.register_blueprint(indiamart_scraper_bp, url_prefix="/api")
app.register_blueprint(master_table_bp)
app.register_blueprint(product_csv_bp)
app.register_blueprint(item_csv_bp)
app.register_blueprint(item_bp, url_prefix="/items")
app.register_blueprint(item_csv_download_bp, url_prefix="/api")
app.register_blueprint(item_duplicate_bp, url_prefix="/api/items")
app.register_blueprint(upload_others_csv_bp)
app.register_blueprint(listing_master_bp, url_prefix="/api")
app.register_blueprint(validation_dashboard_bp, url_prefix="/validation")
app.register_blueprint(dashboard_bp)
app.register_blueprint(product_master_bp, url_prefix="/api/product-master")
app.register_blueprint(report_aggregate_bp)
app.register_blueprint(blinkit_scraper_bp, url_prefix="/api")
app.register_blueprint(unmatched_data_bp, url_prefix="/api/unmatched")
app.register_blueprint(listing_upload_bp, url_prefix="/api/listing-upload")
app.register_blueprint(product_report_bp, url_prefix="/api/product-report")
app.register_blueprint(data_cleaning_bp, url_prefix="/api/cleaning")
app.register_blueprint(category_mapping_bp, url_prefix="/api/category-mapping")
app.register_blueprint(category_coverage_bp, url_prefix="/api/category-coverage")
app.register_blueprint(mapping_bp, url_prefix="/api/mapping")
app.register_blueprint(master_category_bp, url_prefix="/api/master-categories")
app.register_blueprint(dynamic_tier_bp)
app.register_blueprint(data_enrichment_bp, url_prefix="/api/data-enrichment")
app.register_blueprint(
    hbd_cha_alignment_bp,
    url_prefix="/api/hbd-cha-alignment"
)
app.register_blueprint(hbd_reports_bp, url_prefix="/api/hbd-reports")
app.register_blueprint(ingestion_bp, url_prefix="/api")
app.register_blueprint(commerce_bp, url_prefix="/api")
app.register_blueprint(sync_control_bp, url_prefix="/api/sync-control")
app.register_blueprint(readiness_matrix_bp, url_prefix="/api/readiness-matrix")
app.register_blueprint(location_audit_bp, url_prefix="/api/location-audit")

# --- Register Listing & Product Blueprints (Batch) ---
blueprints_listing = [
    (asklaila_bp, "/asklaila"), (atm_bp, "/atm"), (bank_bp, "/bank"),
    (college_dunia_bp, "/college-dunia"), (freelisting_bp, "/freelisting"),
    (gmap_upload_bp, "/google-map"), (google_map_scrape_bp, "/google-map-scrape"),
    (heyplaces_bp, "/heyplaces"), (justdial_bp, "/justdial"), (magicpin_bp, "/magicpin"),
    (nearbuy_bp, "/nearbuy"), (pinda_bp, "/pinda"), (post_office_bp, "/post-office"),
    (schoolgis_bp, "/schoolgis"), (shiksha_bp, "/shiksha"), (yellow_pages_bp, "/yellow-pages"),
    (amazon_upload_bp, "/amazon"), (vivo_bp, "/vivo"), (blinkit_bp, "/blinkit"),
    (zepto_bp, "/zepto"),
    (dmart_bp, "/dmart"), (flipkart_bp, "/flipkart"), (indiamart_bp, "/india-mart"),
    (jiomart_bp, "/jio-mart"), (bigbasket_bp, "/big-basket"),
    (location_master_bp, "/location-master")
]

for bp, prefix in blueprints_listing:
    # Standardizing under /api to match frontend expectations
    app.register_blueprint(bp, url_prefix=f"/api{prefix}")

@app.route('/')
def index():
    return jsonify({"message": "Flask API is running! Clean and Modular."})

@app.route('/health')
@app.route('/api/health')
def health_check():
    return jsonify({"status": "ok", "message": "Backend is reachable"})

if __name__ == '__main__':
    # Run database migrations for local developer execution
    try:
        from utils.db_migrations import run_pending_migrations
        print("[MIGRATIONS] Running Database Migrations (Local/Direct Run)...")
        run_pending_migrations(app)
    except Exception as e:
        print(f"[WARNING] Local migrations check skipped: {e}")

    run_server_only = "--runserver" in sys.argv
    
    ingestor = None
    if run_server_only:
        print("[SERVER] Mode: API Server Only (Background ETL disabled for manual run)")
    else:
        print("[ALL-IN-ONE] Mode: All-in-One (Starting Background Sync Tool...)")
        try:
            ingestor = start_background_etl()
        except FileNotFoundError as e:
            print(f"[WARNING] Background ETL disabled: {e}")
            ingestor = None
        except Exception as e:
            print(f"[ERROR] Failed to start background ETL: {e}")
            ingestor = None
        
        # Daemonize the ingestor thread if possible
        try:
            if ingestor and hasattr(ingestor, 'daemon'):
                ingestor.daemon = True
        except Exception:
            pass

    def shutdown():
        try:
            print('\n🛑 Shutdown requested...')
        except UnicodeEncodeError:
            print('\n[SHUTDOWN] Shutdown requested...')
        if ingestor:
            ingestor.shutdown()
        sys.argv = [sys.argv[0]] # clean args for safe shutdown
        sys.exit(0)

    # --- Run Flask standard server ---
    try:
        try:
            print("Starting Flask standard server on port 8001. Press CTRL+C to quit.")
        except UnicodeEncodeError:
            print("Starting Flask standard server on port 8001. Press CTRL+C to quit.")
        app.run(host='0.0.0.0', port=8001, debug=False) 
    except KeyboardInterrupt:
        shutdown()
