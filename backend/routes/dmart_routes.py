from flask import Blueprint, request

dmart_api_bp = Blueprint('dmart_api_bp', __name__)

@dmart_api_bp.route('/scrape_dmart', methods=['POST'])
def scrape_dmart():
    from routes.commerce_routes import legacy_start
    return legacy_start('dmart', request.get_json(silent=True) or {})
