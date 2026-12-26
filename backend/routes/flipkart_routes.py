from flask import Blueprint, request

flipkart_api_bp = Blueprint('flipkart_api_bp', __name__)

@flipkart_api_bp.route('/scrape_flipkart', methods=['POST'])
def scrape_flipkart():
    from routes.commerce_routes import legacy_start
    return legacy_start('flipkart', request.get_json(silent=True) or {})
