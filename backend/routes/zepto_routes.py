from flask import Blueprint, request

import logging

logger = logging.getLogger(__name__)

zepto_api_bp = Blueprint('zepto_api_bp', __name__)


@zepto_api_bp.route('/scrape_zepto', methods=['POST'])
def scrape_zepto():
    from routes.commerce_routes import legacy_start
    return legacy_start('zepto', request.get_json(silent=True) or {})

