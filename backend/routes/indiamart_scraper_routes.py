from flask import Blueprint, request, jsonify
from extensions import db
from model.scraper_task import ScraperTask

indiamart_scraper_bp = Blueprint('indiamart_scraper_bp', __name__)

@indiamart_scraper_bp.route('/scrape_indiamart', methods=['POST'])
def scrape_indiamart():
    from routes.commerce_routes import legacy_start
    return legacy_start('indiamart', request.get_json(silent=True) or {})

@indiamart_scraper_bp.route('/scrape_indiamart/db-stats', methods=['GET'])
def get_indiamart_db_stats():
    """
    GET /api/scrape_indiamart/db-stats
    Calculates live stats for IndiaMART tables and mappings.
    """
    try:
        from sqlalchemy import text
        
        # Product counts
        product_count = db.session.execute(text("SELECT COUNT(*) FROM indiamart_products")).scalar() or 0
        cat_count = db.session.execute(text("SELECT COUNT(DISTINCT category_name) FROM indiamart_mappings WHERE category_level IS NULL")).scalar() or 0
        brand_count = db.session.execute(text(
            "SELECT COUNT(DISTINCT manufacturer) FROM indiamart_products WHERE manufacturer IS NOT NULL AND manufacturer != ''"
        )).scalar() or 0
        avail_count = db.session.execute(text(
            "SELECT COUNT(*) FROM indiamart_products WHERE Price IS NOT NULL AND Price != ''"
        )).scalar() or 0
        
        # Category mapping breakdown
        cat_breakdown = db.session.execute(text("""
            SELECT category_name, COUNT(*) as cnt
            FROM indiamart_products
            WHERE category_name IS NOT NULL
            GROUP BY category_name
            ORDER BY cnt DESC
            LIMIT 20
        """)).mappings().fetchall()
        
        # Mapping duplicates check (mapping status and active mappings)
        mapping_dupes = db.session.execute(text("""
            SELECT COUNT(*) FROM (
                SELECT platform_category_raw, COUNT(*) c
                FROM platform_category_mapping
                WHERE platform_name = 'IndiaMart' AND is_active = 1
                GROUP BY platform_category_raw HAVING c > 1
            ) x
        """)).scalar() or 0
        
        # Tasks backfill
        last_task = ScraperTask.query.filter_by(
            platform="IndiaMart"
        ).order_by(ScraperTask.id.desc()).first()
        
        last_scrape = {
            "products_scraped": last_task.total_found if last_task else 0,
            "products_inserted": last_task.total_found if (last_task and last_task.status == "COMPLETED") else 0,
            "products_updated": 0,
            "duplicates_prevented": 0,
            "categories_synced": 0
        }

        return jsonify({
            "total_products": int(product_count),
            "total_categories": int(cat_count),
            "distinct_brands": int(brand_count),
            "available_products": int(avail_count),
            "mapping_duplicates": int(mapping_dupes),
            "products_null_category_id": 0,
            "top_categories": [
                {"category": r["category_name"], "count": int(r["cnt"])}
                for r in cat_breakdown
            ],
            "last_scrape_state": last_scrape
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
