from flask import Blueprint, request, jsonify
from extensions import db
from sqlalchemy import text

# Using a unique name to prevent the 'already registered' ValueError
location_master_bp = Blueprint("location_master_unique", __name__)


@location_master_bp.route("/fetch-data", methods=["GET"])
def fetch_location_data():
    """Return deduplicated All-India locations from ref_cha.location_master_canonical (with fallback to Location_Master_India)."""
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    per_page = 20
    offset = (page - 1) * per_page

    area = (request.args.get("area") or "").strip()
    city = (request.args.get("city") or "").strip()
    state = (request.args.get("state") or "").strip()
    pincode = (request.args.get("pincode") or "").strip()

    try:
        has_canonical = db.session.execute(
            text("SELECT to_regclass('ref_cha.location_master_canonical') IS NOT NULL;")
        ).scalar()

        if has_canonical:
            where_clauses = ["1=1"]
            params = {"limit": per_page, "offset": offset}
            if area:
                where_clauses.append("l.area_name ILIKE :area")
                params["area"] = f"%{area}%"
            if city:
                where_clauses.append("(l.city_name ILIKE :city OR COALESCE(l.district_name, '') ILIKE :city)")
                params["city"] = f"%{city}%"
            if state:
                where_clauses.append("(l.state_name ILIKE :state OR COALESCE(l.state_code, '') ILIKE :state)")
                params["state"] = f"%{state}%"
            if pincode:
                where_clauses.append("COALESCE(l.verified_pincode, '') LIKE :pincode")
                params["pincode"] = f"{pincode}%"

            where_str = " AND ".join(where_clauses)
            query = text(f"""
                SELECT
                    l.canonical_loc_id AS id,
                    l.area_name,
                    l.city_name,
                    l.state_name,
                    l.state_code,
                    l.country_name,
                    l.verified_pincode,
                    l.cha_area_id,
                    l.cha_city_id,
                    l.cha_state_id,
                    l.cha_location_id,
                    l.source_provenance,
                    l.is_cha_backed
                FROM ref_cha.location_master_canonical l
                WHERE {where_str}
                ORDER BY l.is_cha_backed DESC, (l.verified_pincode IS NULL) ASC, l.canonical_loc_id ASC
                LIMIT :limit OFFSET :offset;
            """)
            results = db.session.execute(query, params).fetchall()
            data = [
                {
                    "id": row[0],
                    "area": row[1],
                    "city": row[2],
                    "state": f"{row[3]} ({row[4]})" if row[4] else row[3],
                    "state_name": row[3],
                    "state_code": row[4],
                    "country": row[5],
                    "pincode": row[6],
                    "cha_area_id": row[7],
                    "cha_city_id": row[8],
                    "cha_state_id": row[9],
                    "cha_location_id": row[10],
                    "source_provenance": row[11],
                    "is_cha_backed": bool(row[12]),
                    "total_records": 1,
                }
                for row in results
            ]
            total_count = int(
                db.session.execute(
                    text(f"SELECT COUNT(*) FROM ref_cha.location_master_canonical l WHERE {where_str};"),
                    params,
                ).scalar()
                or 0
            )
            total_pages = max(1, (total_count + per_page - 1) // per_page)
            return jsonify({
                "status": "SUCCESS",
                "source": "ref_cha.location_master_canonical",
                "total": total_count,
                "data": data,
                "total_pages": total_pages,
            })

        # Fallback if canonical migration hasn't run yet (PostgreSQL safe syntax)
        where_clauses = ["1=1"]
        params = {"limit": per_page, "offset": offset}
        if area:
            where_clauses.append("l.area_name ILIKE :area")
            params["area"] = f"%{area}%"
        if city:
            where_clauses.append("l.city_name ILIKE :city")
            params["city"] = f"%{city}%"
        if state:
            where_clauses.append("l.state_full_name ILIKE :state")
            params["state"] = f"%{state}%"

        where_str = " AND ".join(where_clauses)
        query = text(f"""
            SELECT
                l.id, l.area_name, l.city_name, l.state_full_name, l.state_short_code, l.country_name
            FROM public."Location_Master_India" l
            WHERE {where_str}
            ORDER BY l.id ASC
            LIMIT :limit OFFSET :offset;
        """)
        results = db.session.execute(query, params).fetchall()
        data = [
            {
                "id": row[0],
                "area": row[1],
                "city": row[2],
                "state": f"{row[3]} ({row[4]})",
                "country": row[5],
                "total_records": 0,
            }
            for row in results
        ]
        total_count = int(
            db.session.execute(
                text(f'SELECT COUNT(*) FROM public."Location_Master_India" l WHERE {where_str};'),
                params,
            ).scalar()
            or 0
        )
        return jsonify({
            "status": "SUCCESS",
            "source": "public.Location_Master_India",
            "total": total_count,
            "data": data,
            "total_pages": max(1, (total_count + per_page - 1) // per_page),
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({"status": "ERROR", "message": str(e)}), 500
