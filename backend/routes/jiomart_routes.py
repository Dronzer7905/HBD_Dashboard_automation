from flask import Blueprint, request, jsonify
from extensions import db

jiomart_api_bp = Blueprint('jiomart_api_bp', __name__)

@jiomart_api_bp.route('/scrape_jiomart', methods=['POST'])
def scrape_jiomart():
    from routes.commerce_routes import legacy_start
    return legacy_start('jiomart', request.get_json(silent=True) or {})

@jiomart_api_bp.route('/jiomart/recent_products', methods=['GET'])
def get_jiomart_recent_products():
    try:
        from model.product_model.additional_products import JioMartProduct, JioMartCategory
        products = db.session.query(
            JioMartProduct, JioMartCategory.category_name
        ).outerjoin(
            JioMartCategory, JioMartProduct.category_id == JioMartCategory.category_id
        ).order_by(
            JioMartProduct.id.desc()
        ).limit(10).all()

        result = []
        for prod, cat_name in products:
            result.append({
                "id": prod.id,
                "sku_id": prod.sku_id,
                "product_name": prod.product_name,
                "brand": prod.brand,
                "price": float(prod.price) if prod.price else 0,
                "mrp": float(prod.mrp) if prod.mrp else 0,
                "quantity": prod.quantity,
                "size": prod.size,
                "category_id": prod.category_id,
                "category_name": cat_name,
                "product_url": prod.product_url,
                "image_url": prod.image_url
            })
        return jsonify(result), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

