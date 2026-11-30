import os
import psycopg2

dash_url = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")
conn = psycopg2.connect(dash_url)
cur = conn.cursor()

cur.execute("""
    SELECT id, city_id, area_name, area_slug 
    FROM ref_cha.areas 
    WHERE city_id = 4999 AND area_name ILIKE '%5th%' AND area_name ILIKE '%koramangala%'
    LIMIT 5;
""")
for r in cur.fetchall():
    print(r)
conn.close()
