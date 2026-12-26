from flask import Blueprint, request, jsonify, current_app
from extensions import db
from model.scraper_task import ScraperTask
import glob

from tasks.deep_scraper_task import run_deep_scraper

scraper_bp = Blueprint('scraper_bp', __name__)

# --- CORRECTED ROUTES (Removed '/api' prefix) ---

@scraper_bp.route('/tasks', methods=['GET'])  # url_prefix makes this /api/tasks
def get_tasks():
    try:
        tasks = ScraperTask.query.order_by(ScraperTask.id.desc()).all()
        return jsonify([{
            "id": t.id,
            "platform": t.platform,
            "query": t.search_query,
            "status": t.status,
            "progress": t.progress,
            "errorMsg": t.error_message
        } for t in tasks]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@scraper_bp.route('/stop', methods=['POST'])  # url_prefix makes this /api/stop
def stop_task():
    data = request.json
    task_id = data.get('task_id')
    if isinstance(task_id, str) and len(task_id) == 32 and all(c in '0123456789abcdef' for c in task_id):
        from routes.commerce_routes import stop_run_identifier
        return stop_run_identifier(task_id)
    task = ScraperTask.query.get(task_id)
    if task:
        task.should_stop = True
        db.session.commit()
        return jsonify({"message": "Stop signal sent"}), 200
    return jsonify({"error": "Task not found"}), 404

@scraper_bp.route('/tasks/<int:task_id>', methods=['DELETE']) # url_prefix makes this /api/tasks/<id>
def delete_task(task_id):
    task = ScraperTask.query.get(task_id)
    if task:
        db.session.delete(task)
        db.session.commit()
        return jsonify({"message": "Task deleted successfully"}), 200
    return jsonify({"error": "Task not found"}), 404

@scraper_bp.route('/scrape', methods=['POST']) # url_prefix makes this /api/scrape
def start_deep_scrape():
    data = request.json
    category = data.get('category')
    city = data.get('city')
    state = data.get('state', '')
    platform = data.get('platform', 'Google Maps')

    # Construct robust query for Google Maps
    if platform == 'Google Maps':
        search_query = f"{category} in {city}, {state}".strip(", ")
    else:
        search_query = f"{category} in {city}"

    # 1. Create Task in DB
    new_task = ScraperTask(
        platform=platform,
        search_query=search_query,
        location=city,
        status="starting"
    )
    db.session.add(new_task)
    db.session.commit()

    # 2. Dispatch scraper as a background process (like other scrapers)
    import sys
    import os
    import subprocess
    
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    log_dir = os.path.join(backend_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file_path = os.path.join(log_dir, f"google_map_task_{new_task.id}.log")
    
    script = f"""
import sys
import os
sys.path.insert(0, r'{backend_dir}')
from app import app
from services.scrapers.google_maps_service import run_google_maps_scraper
run_google_maps_scraper({new_task.id}, app)
"""
    cmd = [sys.executable, "-u", "-c", script.strip()]
    
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    
    log_file = open(log_file_path, "a", encoding="utf-8")
    subprocess.Popen(
        cmd,
        cwd=backend_dir,
        env=env,
        stdout=log_file,
        stderr=log_file
    )

    return jsonify({"message": "Deep Scraper Started", "task_id": new_task.id}), 202

@scraper_bp.route('/tasks/<int:task_id>', methods=['GET'])
def get_task(task_id):
    try:
        task = ScraperTask.query.get(task_id)
        if task:
            return jsonify(task.to_dict()), 200
        return jsonify({"error": "Task not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@scraper_bp.route('/tasks/<int:task_id>/logs', methods=['GET'])
def get_task_logs(task_id):
    try:
        import os
        backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        log_dir = os.path.join(backend_dir, "logs")
        log_file_path = os.path.join(log_dir, f"dmart_task_{task_id}.log")
        
        log_file_path = os.path.join(backend_dir, "logs", f"dmart_task_{task_id}.log")
        if not os.path.exists(log_file_path):
            log_file_path = os.path.join(backend_dir, "logs", f"zepto_task_{task_id}.log")
        if not os.path.exists(log_file_path):
            log_file_path = os.path.join(backend_dir, "logs", f"flipkart_task_{task_id}.log")
        if not os.path.exists(log_file_path):
            log_file_path = os.path.join(backend_dir, "logs", f"google_map_task_{task_id}.log")
            
        if not os.path.exists(log_file_path):
            matches = glob.glob(os.path.join(log_dir, f"*_task_{task_id}.log"))
            if matches:
                log_file_path = matches[0]

        if not os.path.exists(log_file_path):
            return jsonify({"logs": []}), 200
        try:
            with open(log_file_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except (PermissionError, FileNotFoundError):
            lines = []
            
        cleaned_lines = [line.strip() for line in lines if line.strip()]
        return jsonify({"logs": cleaned_lines}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@scraper_bp.route('/results', methods=['GET']) # url_prefix makes this /api/results
def api_results():
    pass

@scraper_bp.route('/tasks/blinkit-stats', methods=['GET'])
def get_blinkit_global_stats():
    """Quick stats for Blinkit tables — used by header status widget."""
    try:
        from sqlalchemy import text, create_engine
        from config import config
        engine = create_engine(config.SQLALCHEMY_DATABASE_URI, pool_pre_ping=True)
        with engine.connect() as conn:
            pc = conn.execute(text("SELECT COUNT(*) FROM blinkit")).scalar()
            cc = conn.execute(text("SELECT COUNT(*) FROM blinkit_mapping")).scalar()
        from flask import jsonify
        return jsonify({"total_products": int(pc or 0), "total_categories": int(cc or 0)}), 200
    except Exception as e:
        from flask import jsonify
        return jsonify({"error": str(e)}), 500

@scraper_bp.route('/tasks/indiamart-stats', methods=['GET'])
def get_indiamart_global_stats():
    """Quick stats for IndiaMART tables — used by header status widget and dashboard."""
    try:
        from sqlalchemy import text, create_engine
        from config import config
        engine = create_engine(config.SQLALCHEMY_DATABASE_URI, pool_pre_ping=True)
        with engine.connect() as conn:
            pc = conn.execute(text("SELECT COUNT(*) FROM indiamart_products")).scalar()
            cc = conn.execute(text("SELECT COUNT(DISTINCT category_name) FROM indiamart_mappings WHERE category_level IS NULL")).scalar()
            mc = conn.execute(text("SELECT COUNT(*) FROM platform_category_mapping WHERE platform_name = 'IndiaMart'")).scalar()
        from flask import jsonify
        return jsonify({
            "total_products": int(pc or 0),
            "total_categories": int(cc or 0),
            "total_mappings": int(mc or 0)
        }), 200
    except Exception as e:
        from flask import jsonify
        return jsonify({"error": str(e)}), 500

@scraper_bp.route('/tasks/google-map-stats', methods=['GET'])
def get_google_map_stats():
    """Quick stats for Google Maps table."""
    try:
        from sqlalchemy import text, create_engine
        from config import config
        engine = create_engine(config.SQLALCHEMY_DATABASE_URI, pool_pre_ping=True)
        with engine.connect() as conn:
            # Note: We track g_map_master_table and google_map (raw scraped)
            total_raw = conn.execute(text("SELECT COUNT(*) FROM google_map")).scalar()
            total_master = conn.execute(text("SELECT COUNT(*) FROM master_table WHERE data_source = 'Google Maps'")).scalar()
        from flask import jsonify
        return jsonify({
            "total_raw_scraped": int(total_raw or 0),
            "total_master_integrated": int(total_master or 0)
        }), 200
    except Exception as e:
        from flask import jsonify
        return jsonify({"error": str(e)}), 500
