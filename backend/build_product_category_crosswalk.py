"""
Build Product Category Crosswalk (HBD product_category_master -> CHA page_product_categories)
===========================================================================================
1. Syncs ref_cha.page_product_categories and ref_cha.page_categories from CityHangaround.
2. Builds ref_cha.product_category_crosswalk mapping every HBD product_category_master.id
   to CityHangaround's page_product_categories.id (plus resolved root category_id & subcategory_id).
"""

import argparse
import os
import re
import unicodedata
import psycopg2
from psycopg2.extras import execute_batch, execute_values

CHA_URL = (
    os.getenv("CHA_URL")
    or "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
)
DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)


def normalize_name(text: str) -> str:
    if not text:
        return ""
    val = unicodedata.normalize("NFKC", str(text)).lower()
    val = val.replace("&", " and ")
    val = val.replace("jewellery", "jewelry")
    val = re.sub(r"['’]", "", val)
    val = re.sub(r"[^a-z0-9]+", " ", val)
    return " ".join(val.split())


# Exact Hindi/Devanagari category translations -> verified English CHA page_product_categories targets
HINDI_CATEGORY_MAP = {
    "खेल, फिटनेस और आउटडोर": "sports and fitness",
    "होम और किचन": "home and kitchen",
    "पुरुषों के सनग्लासेस": "fashion",
    "पुरुषों के शूज़": "shoes",
    "महिलाओं के जूते": "shoes",
    "सूटकेस, चेक इन और स्ट्रॉली": "wallets and luggage",
    "हैंडबैग और पर्स": "shoes and handbags",
    "amazon फैशन": "fashion",
    "मेकअप": "makeup",
    "पुरुषों के टी-शर्ट्स और पोलोज़": "mens clothing",
    "एक्सेसरीज़": "clothing and accessories",
    "खुशबू": "fragrances",
    "पुरुषों के इनरवियर": "mens clothing",
    "पुरुषों के शर्ट्स": "mens clothing",
    "महिलाओं की लॉन्जरी और नाइटवियर": "womens clothing",
    "पुरुषों के हैट्स और कैप्स": "mens clothing",
    "महिलाओं के वेस्टर्न वियर": "womens clothing",
    "पुरुषों की जीन्स": "mens clothing",
    "बालों की देखभाल": "hair care",
    "महिलाओं के सनग्लासेस": "fashion",
    "स्नान और शावर": "bath and body",
    "पुरषों के बटुए": "wallets and luggage",
    "महिलाओं के फ़ैशन वाले सैंडल": "shoes and handbags",
    "पुरुषों के फ़ॉर्मल शूज़": "shoes",
    "पुरुषों की टाई": "mens clothing",
    "पुरुषों के कैज़ुअल शूज़": "shoes",
    "बैकपैक्‍स": "bags",
    "पुरुषों के स्पोर्ट्स और आउटडोर जूते": "shoes",
    "घड़ियां": "watches",
    "पुरुषों बेल्ट": "mens clothing",
    "औद्योगिक और वैज्ञानिक": "industrial and scientific",
    "ट्रैवल एक्सेसरीज़": "wallets and luggage",
    "पुरुषों के गहने और आभूषण": "jewellery",
    "लड़कियों के गहने और आभूषण": "jewellery",
    "सामान एवं बैग": "bags",
    "आभूषण": "jewellery",
    "पुरुषों के कुर्ता सेट": "mens clothing",
    "डॉग्ज़": "pet supplies",
    "कंप्यूटर और सहायक उपकरण": "computers and accessories",
    "त्वचा की देखभाल": "skin care",
    "संगीत वाद्ययंत्र": "musical instruments",
    "गृह सज्जा": "home decoration",
    "घरेलू सामग्री": "home care",
    "बटुए और पॉकेट आर्गेनाइज़र": "wallets and luggage",
    "mp3 प्‍लेयर आर्मबैंड": "electronics",
    "ऑडियो हेडफ़ोन": "audio headphones",
    "गतिविधि ट्रैकर्स": "wearable technology",
    "फ़िश और एक्वेटिक्स": "pet supplies",
    "कुशन और कुशन कवर": "home and kitchen",
    "स्नैक फूड": "snack foods",
    "स्वेटशर्ट और हुडीज़": "clothing and accessories",
    "हाई-फ़ाई और होम ऑडियो स्पीकर्स": "home audio and theater products",
    "कॉन्टेक्ट लेंसेस": "health and personal care",
    "स्ट्रेंथ ट्रेनिंग इक्विपमेंट": "sports and fitness",
    "बिल्लियाँ": "pet supplies",
    "महिलाओं के बैली फ़्लेट्स": "shoes",
    "अंदरुनी देखभाल और स्वच्छता उत्पाद": "personal care products",
    "बेडिंग और लिनेन": "home and kitchen",
    "कैमरे और फ़ोटो के लिए बैटरियाँ और चार्जर्स": "camera and photo",
    "फ़ुटबॉल": "sports and fitness",
    "ऑफिस के प्रोडक्ट": "office supplies",
    "फ़ोटो स्‍टूडियो और लाइटिंग": "camera and photo",
    "व्यायाम और स्वास्थ्य एक्सेसरीज़": "sports and fitness",
    "नेटवर्किंग उपकरण": "networking devices",
    "कैमरा और फ़ोटो फ़िल्टर्स": "camera and photo",
    "आहार और पोषण": "health food",
    "पक्षी": "pet supplies",
    "रकसैक और ट्रेकिंग बैकपैक": "bags",
    "एक्सटर्नल डिवाइस और डेटा स्टोरेज": "external devices and data storage",
    "कार्पेट और रग्स": "home and kitchen",
    "ट्राइपॉड और मोनोपॉड": "camera and photo",
    "हेलमेट": "automotive",
    "स्वास्थ्य देखभाल के डिवाइसेस": "health and personal care",
    "स्मॉल एनीमल": "pet supplies",
    "स्लिप कवर": "home and kitchen",
    "स्‍क्रीन गार्ड": "cell phone accessories",
    "कैमरा और फ़ोटो क्‍लीनर": "camera and photo",
    "कंपोनेंट": "components",
    "पुरुषों के कोट, जैकेट और निहित": "mens clothing",
    "ट्रैवल डफल्स": "bags",
    "सर्विलेंस कैमरे": "security and surveillance equipment",
    "योगा": "sports and fitness",
    "बैग और बैकपैक्स": "bags",
    "स्पोर्ट्स सप्लिमेंट": "health and wellness",
    "किचन के लिए स्टोरेज और कंटेनर": "home and kitchen",
    "व्यक्तिगत देखभाल के उपकरण": "personal care",
    "सेल फोन केस और कवर": "cell phone cases and covers",
    "किचन और डाइनिंग": "home and kitchen",
    "पुरुषों के सूट्स, ब्लेज़र्स और वेस्टकोट": "mens clothing",
    "कॉफी, टी और पेय पदार्थ": "beverages",
    "ट्राइपॉड और मोनोपॉड एक्सेसरी": "camera and photo",
    "लूज़ जैमस्टोन और डायमंड": "jewellery",
    "फ़्लैश एक्सेसरी": "camera and photo",
    "कंप्यूटर एक्सेसरी": "accessories and peripherals",
    "मॉनीटर": "computers and accessories",
    "हीटिंग, कूलिंग और एयर क्वालिटी": "appliances",
    "वयस्कों के डायपर्स और इनकंटिनेंस": "health and personal care",
    "लेंस एक्सेसरी": "camera and photo",
    "डिजिटल कैमरा एक्‍सेसरीज़": "cameras and photography",
    "वीडियो कैमरा एक्सेसरीज़": "cameras and camcorders",
    "बैडमिंटन": "sports and fitness",
    "लैपटॉप": "laptops",
    "क्राफ़्ट मटेरियल्स": "arts crafts and sewing",
    "महिलाओं के फैशन": "womens clothing",
    "कैमरे और फ़ोटो के लिए केस और बैग": "camera and photo",
    "इनडोर लाइटिंग": "home decoration",
    "व्यक्तिगत देखभाल": "personal care",
    "क्रिकेट उपकरण": "sports and fitness",
    "घरेलू सफाई की आपूर्ति": "home care",
    "लक्ज़री ब्यूटी": "beauty and personal care",
    "महिलाओं की ब्रा और स्पोर्ट्‍स ब्रा": "womens clothing",
    "सॉफ्टवेयर": "software",
    "फ़िल्म": "movies and tv",
    "किचन और होम अप्लाएंसेस": "home and kitchen",
    "लड़कों के गहने और आभूषण": "jewellery",
    "पुरुषों के कुर्ते": "mens clothing",
    "साइकलिंग": "sports and fitness",
    "महिलाओं के गहने और आभूषण": "jewellery",
    "पुरुषों के मफ़लर और स्कार्फ़": "mens clothing",
    "मोबाइल और एक्सेसरी": "mobiles and accessories",
    "महिलाओं की लहंगा चोली": "womens clothing",
    "महिलाओं के ड्रेसेस और जंपसूट्स": "womens clothing",
    "यौन स्वास्थ और कामुकता": "health and personal care",
    "प्मेमोरी कार्ड": "external devices and data storage",
    "पुरुषों के विंटरवियर": "mens clothing",
    "पुरुषों के फ़ॉर्मल ट्राउज़र्स": "mens clothing",
    "परिवार का पोषण": "health food",
    "प्रिंटर": "printers",
    "आयुर्वेद उत्पाद": "ayurvedic",
    "टेलिस्कोप एक्सेसरी": "camera and photo",
    "पुरुषों के स्पोर्ट्स शॉर्ट्स": "mens clothing",
    "सेल फोन पोर्टेबल पावर बैंक": "power accessories",
    "सभी कैटेगरी": "home and kitchen",
    "पुरुषों के ट्रैक पैंट": "mens clothing",
    "डेस्कटॉप": "desktops",
    "पुरुषों का फैशन": "mens clothing",
    "कार और मोटरबाइक": "car and motorbike",
    "पुरुषों के नेहरू जैकेट": "mens clothing",
    "पुरुषों के फ़ॉर्मल शर्ट्स": "mens clothing",
    "महिलाओं के स्पोर्ट्‍सवियर": "womens clothing",
    "डाइनिंग टेबल": "home and kitchen",
    "एक्सरसाइज़ और फ़िटनेस एरोबिक ट्रेनिंग मशीन": "sports and fitness",
    "रेफ्रिजरेटर": "refrigerators",
    "पुरुषों के स्‍वेटर्स": "mens clothing",
    "व्यायाम और स्वास्थ्य": "sports and fitness",
    "एयर कूलर": "appliances",
    "एक्शन कैमरा एक्सेसरीज़": "cameras and photography",
    "पुरुषों के थर्मल अंडरवियर": "mens clothing",
    "वैक्यूम और फ़्लोर केयर": "appliances",
    "महिलाओं के कुर्ते और कुर्तियां": "womens clothing",
    "पुरुषों के कपड़े": "mens clothing",
    "बेबी के गहने और आभूषण": "jewellery",
    "कैमकॉर्डर, कैमरा और दूरबीन के लिए पट्टियां": "camera and photo",
    "पुरषों के ग्लोव्स": "mens clothing",
    "बेडशीट्स": "home and kitchen",
    "पुरुषों के स्पोर्ट्स शर्ट्स एंड टीज़": "mens clothing",
    "किराना और स्वादिष्ट फूड्स": "grocery and gourmet foods",
    "मोबाइल एक्सेसरी": "mobiles and accessories",
    "हेल्थ एवं पर्सनल केयर": "health and personal care",
    "कैम्पिंग और हाइकिंग के लिए हेडलैम्प": "outdoor living",
    "टैबलेट": "computers and accessories",
    "पुरुषों के देसी स्टोल": "mens clothing",
    "पुरषों के घड़ियां": "watches",
    "शू एक्सेसरीज़ और केअर प्रोडक्ट्": "shoes",
    "वाशिंग मशीन और ड्रायर": "clothes washing machines",
    "पुरुषों की धोती": "mens clothing",
    "गार्डन और आउटडोर": "patio and garden",
    "आयरन्स": "appliances",
    "टेलीविज़न": "televisions and video products",
    "फ़ाइन आर्ट": "arts crafts and sewing",
    "महिलाओं के हैंडबैग": "shoes and handbags",
    "स्पोर्ट्स कलेक्‍टिबल": "collectibles",
    "मिक्सर ग्राइंडर्स": "appliances",
    "होम थिएटर सिस्टम": "home audio and theater products",
    "स्टॉप वॉचेज़": "watches",
    "डीप फैट फ़्रायर्स": "appliances",
    "एयर कंडीशनर": "appliances",
    "सौंदर्य": "beauty and personal care",
    "डिजिटल slr कैमरे": "cameras and camcorders",
    "पुरुषों के स्पोर्ट्स कोट और ब्लेज़र्स": "mens clothing",
    "रूम हीटर": "appliances",
}
HINDI_CATEGORY_NORM = {unicodedata.normalize("NFKC", k).strip().lower(): v for k, v in HINDI_CATEGORY_MAP.items()}


CURATED_SYNONYMS = {
    "apparel clothing and garments": "clothing and accessories",
    "vegetables fruits grains dairy and fmcg grocery": "grocery and gourmet foods",
    "consumer electronics and household appliances": "electronics",
    "furniture furniture supplies and furniture hardware": "home and kitchen",
    "housewares home appliances and household decorations": "home and kitchen",
    "tools machine tools power tools and hand tools": "industrial and scientific",
    "building construction material equipment and real estate": "industrial and scientific",
    "computer hardware peripherals it and office supplies": "computers and accessories",
    "medical hospital equipment and supplies": "health and personal care",
    "gifts crafts antiques and handmade": "arts crafts and sewing",
    "automobiles spare parts and accessories": "automotive",
    "precious jewelry": "jewellery",
    "statement jewelry": "jewellery",
    "kids fashion": "kids clothing",
    "mens sportswear store": "mens clothing",
    "mixer grinders in kitchen and home appliances": "appliances",
    "groceries": "grocery and gourmet foods",
    "grocery": "grocery and gourmet foods",
    "dmart grocery": "grocery and gourmet foods",
    "foodgrains oil and masala": "pantry staples",
    "atta rice and dal": "flours and grains",
    "snacks and branded foods": "snack foods",
    "snacks and sweets": "snack foods",
    "munchies": "snack foods",
    "sweet tooth": "candy and chocolate",
    "bakery cakes and dairy": "breads and bakery",
    "bakery and biscuits": "snacks and biscuits",
    "dairy bread and eggs": "dairy",
    "gourmet and world food": "grocery and gourmet foods",
    "organic and gourmet": "grocery and gourmet foods",
    "kitchen garden and pets": "home and kitchen",
    "home furnishing and decor": "home decoration",
    "home utility and organisers": "home and kitchen",
    "shop by room": "home and kitchen",
    "seasonal and more": "seasonal",
    "electronics and appliances": "electronics",
    "electronics and electricals": "electronics",
    "pharma and wellness": "health and personal care",
    "beauty and cosmetics": "beauty and personal care",
    "tea coffee and health drinks": "beverages",
    "breakfast and instant food": "breakfast foods",
    "home and office": "office supplies",
    "furnishing": "home and kitchen",
    "home decor": "home decoration",
    "kitchen cookware and serveware": "home and kitchen",
    "home lighting": "home decoration",
    "exercise fitness": "sports and fitness",
    "industrial and scientific tools": "industrial and scientific",
    "bed room furniture": "home and kitchen",
    "textile and fabric": "fabric and apparel crafting",
    "industrial and engineering products spares and supplies": "industrial and scientific",
    "fertilizers seeds agro machines and animal husbandry": "patio and garden",
    "scientific measuring laboratory instruments and supplies": "industrial and scientific",
    "mechanical components and parts": "industrial and scientific",
    "metals minerals ores and alloys": "industrial and scientific",
    "packaging material supplies and machines": "industrial and scientific",
    "industrial plants machinery and equipment": "industrial and scientific",
    "chemicals dyes and allied products": "industrial and scientific",
    "food processing plants and machinery": "industrial and scientific",
    "chemical plants and machinery": "industrial and scientific",
    "cnc machines and lathe machines": "industrial and scientific",
    "fruits vegetables": "fresh produce",
    "fruits and vegetables": "fresh produce",
    "vegetables and fruits": "fresh produce",
    "eggs meat and fish": "meat and seafood",
    "cold drinks juices": "beverages",
    "cold drinks and juices": "beverages",
    "tea coffee more": "beverages",
    "dairy bread eggs": "dairy",
    "biscuits drinks packaged foods": "snack foods",
    "kids shoes": "shoes",
    "fashion jewelry": "jewellery",
    "mobile phones and accessories": "cell phones and accessories",
    "smartphones": "mobile phones",
    "mens grooming": "personal care",
    "home cleaners and bathroom needs": "home care",
    "cleaning and household": "home care",
    "cleaning essentials": "home care",
    "personal care and beauty": "beauty and personal care",
    "tvs and appliances": "appliances",
    "tv": "televisions",
    "tvs": "televisions",
    # Common Mapping Required leaves
    "highlighter": "office supplies",
    "whiteboard marker": "office supplies",
    "permanent marker": "office supplies",
    "ball pen": "office supplies",
    "glue stick": "office supplies",
    "stapler": "office supplies",
    "notepad": "office supplies",
    "paper clips": "office supplies",
    "pin board": "office supplies",
    "punching machine": "office supplies",
    "adhesive tape": "office supplies",
    "compass box": "office supplies",
    "sharpener": "office supplies",
    "calculator": "office supplies",
    "fertilizer": "patio and garden",
    "seeds": "patio and garden",
    "trowel": "patio and garden",
    "garden gloves": "patio and garden",
    "hand fork": "patio and garden",
    "grow bag": "patio and garden",
    "watering can": "patio and garden",
    "garden soil": "patio and garden",
    "pruning shears": "patio and garden",
    "hose pipe": "patio and garden",
    "plant pot": "patio and garden",
    "body mist": "fragrances",
    "face serum": "skin care",
    "eyebrow pencil": "makeup",
    "foundation": "makeup",
    "blush": "makeup",
    "makeup brush set": "makeup",
    "nail polish remover": "makeup",
    "sanitizer": "health and personal care",
    "pacifier": "baby products",
    "feeding bottle": "baby products",
    "baby soap": "baby products",
    "sipper bottle": "home and kitchen",
    "shaker bottle": "sports and fitness",
    "skipping rope": "sports and fitness",
    "table tennis bat": "sports and fitness",
    "gym ball": "sports and fitness",
    "gym gloves": "sports and fitness",
    "shuttlecock": "sports and fitness",
    "wrist support": "sports and fitness",
    "stumps": "sports and fitness",
    "mosquito net": "home and kitchen",
}


def slugify(text: str) -> str:
    if not text:
        return ""
    val = unicodedata.normalize("NFKC", str(text)).lower().strip()
    val = val.replace("&", " and ")
    val = re.sub(r"[^a-z0-9\s-]", "", val)
    return re.sub(r"[-\s]+", "-", val).strip("-")


def singularize(norm_text: str) -> str:
    words = norm_text.split()
    out = []
    for w in words:
        if len(w) > 4 and w.endswith("ies"):
            out.append(w[:-3] + "y")
        elif len(w) > 4 and w.endswith("es") and not w.endswith(("ses", "xes", "zes", "ches", "shes")):
            out.append(w[:-1])
        elif len(w) > 4 and w.endswith(("ches", "shes", "xes", "ses")):
            out.append(w[:-2])
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            out.append(w[:-1])
        else:
            out.append(w)
    return " ".join(out)


GENERIC_BLACKLIST = {"all", "other", "others", "general", "misc", "miscellaneous", "more", "new"}


def run(local_only: bool = True):
    cha_conn = None
    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = False
    dash_cur = dash_conn.cursor()

    if local_only:
        dash_cur.execute("""
            SELECT id, parent_id, name, slug, 'Active' AS status
            FROM ref_cha.page_product_categories
            ORDER BY id;
        """)
        cha_ppc_rows = dash_cur.fetchall()
        print(f"[1/4] Loaded local ref_cha.page_product_categories mirror: {len(cha_ppc_rows):,} categories (zero CHA writes).")
    else:
        cha_conn = psycopg2.connect(CHA_URL)
        cha_cur = cha_conn.cursor()

        # 1. Refresh ref_cha.page_product_categories & ref_cha.page_categories
        cha_cur.execute("""
            SELECT id, parent_id, name, slug, status
            FROM public.page_product_categories
            WHERE status = 'Active'
            ORDER BY id;
        """)
        cha_ppc_rows = cha_cur.fetchall()

        dash_cur.execute("""
            CREATE SCHEMA IF NOT EXISTS ref_cha;
            CREATE TABLE IF NOT EXISTS ref_cha.page_categories (
                id BIGINT PRIMARY KEY,
                parent_id BIGINT,
                name VARCHAR(255) NOT NULL,
                slug VARCHAR(255),
                status VARCHAR(50)
            );
        """)

        dash_cur.execute("SELECT COUNT(*) FROM ref_cha.page_product_categories;")
        existing_ppc_cnt = dash_cur.fetchone()[0]
        if existing_ppc_cnt != len(cha_ppc_rows):
            execute_values(
                dash_cur,
                """
                INSERT INTO ref_cha.page_product_categories (id, parent_id, name, slug)
                VALUES %s
                ON CONFLICT (id) DO UPDATE SET
                    parent_id = EXCLUDED.parent_id,
                    name = EXCLUDED.name,
                    slug = EXCLUDED.slug;
                """,
                [(r[0], r[1], r[2], r[3]) for r in cha_ppc_rows],
                page_size=2000,
            )

        cha_cur.execute("""
            SELECT id, parent_id, name, slug, status
            FROM public.page_categories
            ORDER BY id;
        """)
        cha_pc_rows = cha_cur.fetchall()
        dash_cur.execute("SELECT COUNT(*) FROM ref_cha.page_categories;")
        existing_pc_cnt = dash_cur.fetchone()[0]
        if existing_pc_cnt != len(cha_pc_rows):
            execute_values(
                dash_cur,
                """
                INSERT INTO ref_cha.page_categories (id, parent_id, name, slug, status)
                VALUES %s
                ON CONFLICT (id) DO UPDATE SET
                    parent_id = EXCLUDED.parent_id,
                    name = EXCLUDED.name,
                    slug = EXCLUDED.slug,
                    status = EXCLUDED.status;
                """,
                cha_pc_rows,
                page_size=2000,
            )
        print(f"[1/4] Refreshed ref_cha mirrors: {len(cha_ppc_rows):,} product categories, {len(cha_pc_rows):,} business categories.")

    # Build lookup structures for CHA page_product_categories (supporting multiple parents per name!)
    ppc_by_id = {}
    by_exact_norm = {}
    by_slug = {}
    by_singular = {}

    for pid, parent_id, name, slug, _ in cha_ppc_rows:
        ppc_by_id[pid] = (pid, parent_id, name, slug)
        nn = normalize_name(name)
        if nn:
            by_exact_norm.setdefault(nn, []).append(pid)
        sl = (slug or "").strip().lower()
        if sl:
            by_slug.setdefault(sl, []).append(pid)
        sn = singularize(nn)
        if sn:
            by_singular.setdefault(sn, []).append(pid)

    def resolve_root_and_sub(ppc_id):
        if not ppc_id or ppc_id not in ppc_by_id:
            return (None, None)
        curr = ppc_id
        visited = set()
        while curr in ppc_by_id and ppc_by_id[curr][1] is not None and ppc_by_id[curr][1] in ppc_by_id:
            if curr in visited:
                break
            visited.add(curr)
            curr = ppc_by_id[curr][1]
        if curr == ppc_id:
            return (ppc_id, None)
        return (curr, ppc_id)

    STOP = {"and", "or", "in", "of", "for", "with", "all", "more", "other", "others", "the"}

    def pick_best_candidate(cand_ids, pcm_path, pcm_cat, is_root_pcm):
        if not cand_ids:
            return None
        if len(cand_ids) == 1:
            return cand_ids[0]

        path_tokens = {w for w in normalize_name(f"{pcm_cat or ''} {pcm_path or ''}").split() if w not in STOP and len(w) > 2}

        def score_pid(pid):
            root_id, _ = resolve_root_and_sub(pid)
            parent_id = ppc_by_id[pid][1]
            root_name = ppc_by_id[root_id][2] if root_id in ppc_by_id else ""
            parent_name = ppc_by_id[parent_id][2] if parent_id and parent_id in ppc_by_id else ""
            anc_tokens = {w for w in normalize_name(f"{root_name} {parent_name}").split() if w not in STOP and len(w) > 2}

            overlap = len(path_tokens & anc_tokens)
            # Penalize mismatched parent domains when pcm has a clear domain
            is_root = 1 if parent_id is None else 0
            root_bonus = 2 if (is_root_pcm and is_root) else (1 if not is_root_pcm and not is_root else 0)
            # Domain sanity bonuses for ambiguous leaf names across CHA roots
            leaf_norm = normalize_name(ppc_by_id[pid][2])
            domain_bonus = 0
            if leaf_norm in ("men", "women", "bottom wear", "top wear", "innerwear and loungewear", "winter wear", "ethnic wear") and root_id == 23887:
                domain_bonus = 5
            elif leaf_norm in ("stationery",) and root_id == 23903:
                domain_bonus = 5
            elif leaf_norm in ("appliances",) and root_id == 23876:
                domain_bonus = 5
            # Tie-break: prefer lower root_id (canonical Amazon-derived roots 23876..23920)
            canonical_root_bonus = 1 if (root_id and 23876 <= root_id <= 23920) else 0
            return (overlap, domain_bonus, root_bonus, canonical_root_bonus, -pid)

        return max(cand_ids, key=score_pid)

    # 2. Load manual/existing verified alignments from public.hbd_cha_category_alignment
    dash_cur.execute("""
        SELECT hbd_product_category_id, cha_product_category_id
        FROM public.hbd_cha_category_alignment
        WHERE alignment_status = 'matched' AND cha_product_category_id IS NOT NULL;
    """)
    manual_alignments = {r[0]: r[1] for r in dash_cur.fetchall()}

    # 3. Load all product_category_master rows
    dash_cur.execute("""
        SELECT id, marketplace_name, category_name, subcategory_name, child_category_name, category_path
        FROM public.product_category_master
        ORDER BY id;
    """)
    pcm_rows = dash_cur.fetchall()

    dash_cur.execute("""
        DROP TABLE IF EXISTS ref_cha.product_category_crosswalk;
        CREATE TABLE ref_cha.product_category_crosswalk (
            pcm_id INT PRIMARY KEY,
            marketplace_name VARCHAR(100),
            pcm_leaf_name TEXT,
            pcm_category_path TEXT,
            cha_product_category_id BIGINT,
            cha_product_category_name TEXT,
            cha_root_category_id BIGINT,
            cha_subcategory_id BIGINT,
            confidence_score INT,
            match_type TEXT,
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        CREATE INDEX idx_pcc_cha_id ON ref_cha.product_category_crosswalk(cha_product_category_id);
        CREATE INDEX idx_pcc_root_id ON ref_cha.product_category_crosswalk(cha_root_category_id);
    """)

    crosswalk_rows = []
    match_stats = {}

    for pcm_id, mp, cat, sub, child, path in pcm_rows:
        leaf = (child or sub or cat or "").strip()
        # Extract last segment of path if leaf is empty or equals top-level while path has '>'
        if path and ">" in path and not child and not sub:
            parts = [p.strip() for p in path.split(">") if p.strip()]
            if parts:
                leaf = parts[-1]

        matched_ppc_id = None
        conf = 0
        mtype = "UNMATCHED"

        # Tier 1: existing verified alignment
        if pcm_id in manual_alignments and manual_alignments[pcm_id] in ppc_by_id:
            matched_ppc_id = manual_alignments[pcm_id]
            conf = 100
            mtype = "ALIGNMENT_TABLE"
        else:
            # Build candidate names from most specific to broader parent
            candidates = []
            for cand in [leaf, sub, cat]:
                c = (cand or "").strip()
                if c and c not in candidates:
                    candidates.append(c)
            if path and ">" in path:
                for p in reversed([x.strip() for x in path.split(">") if x.strip()]):
                    if p not in candidates:
                        candidates.append(p)

            is_root_pcm = not sub and not child and (not path or ">" not in path)
            for idx, cand in enumerate(candidates):
                is_leaf = (idx == 0)
                cand_unicode_norm = unicodedata.normalize("NFKC", cand).strip().lower()
                if cand_unicode_norm in HINDI_CATEGORY_NORM:
                    hi_norm = normalize_name(HINDI_CATEGORY_NORM[cand_unicode_norm])
                    if hi_norm in by_exact_norm:
                        matched_ppc_id = pick_best_candidate(by_exact_norm[hi_norm], path, cat, is_root_pcm)
                        conf = 94 if is_leaf else 84
                        mtype = "HINDI_TRANSLATED" if is_leaf else "PARENT_HINDI"
                        break

                nc = normalize_name(cand)
                if not nc or nc in GENERIC_BLACKLIST:
                    continue
                # Prefer curated synonym first for known ambiguous short names like 'tv'
                if nc in ("tv", "tvs") and nc in CURATED_SYNONYMS:
                    syn_norm = normalize_name(CURATED_SYNONYMS[nc])
                    if syn_norm in by_exact_norm:
                        matched_ppc_id = pick_best_candidate(by_exact_norm[syn_norm], path, cat, is_root_pcm)
                        conf = 95 if is_leaf else 85
                        mtype = "SYNONYM_LEAF" if is_leaf else "PARENT_SYNONYM"
                        break
                if nc in by_exact_norm:
                    matched_ppc_id = pick_best_candidate(by_exact_norm[nc], path, cat, is_root_pcm)
                    conf = 100 if is_leaf else 85
                    mtype = "EXACT_LEAF" if is_leaf else "PARENT_EXACT"
                    break
                sc = slugify(cand)
                if sc in by_slug:
                    matched_ppc_id = pick_best_candidate(by_slug[sc], path, cat, is_root_pcm)
                    conf = 95 if is_leaf else 82
                    mtype = "SLUG_LEAF" if is_leaf else "PARENT_SLUG"
                    break
                snc = singularize(nc)
                if snc in by_singular:
                    matched_ppc_id = pick_best_candidate(by_singular[snc], path, cat, is_root_pcm)
                    conf = 92 if is_leaf else 80
                    mtype = "SINGULAR_LEAF" if is_leaf else "PARENT_SINGULAR"
                    break
                if nc in CURATED_SYNONYMS:
                    syn_norm = normalize_name(CURATED_SYNONYMS[nc])
                    if syn_norm in by_exact_norm:
                        matched_ppc_id = pick_best_candidate(by_exact_norm[syn_norm], path, cat, is_root_pcm)
                        conf = 90 if is_leaf else 80
                        mtype = "SYNONYM_LEAF" if is_leaf else "PARENT_SYNONYM"
                        break

        cha_name = ppc_by_id[matched_ppc_id][2] if matched_ppc_id else None
        root_id, sub_id = resolve_root_and_sub(matched_ppc_id)
        crosswalk_rows.append((
            pcm_id, mp, leaf, path, matched_ppc_id, cha_name, root_id, sub_id, conf, mtype
        ))
        match_stats[mtype] = match_stats.get(mtype, 0) + 1

    execute_values(
        dash_cur,
        """
        INSERT INTO ref_cha.product_category_crosswalk (
            pcm_id, marketplace_name, pcm_leaf_name, pcm_category_path,
            cha_product_category_id, cha_product_category_name,
            cha_root_category_id, cha_subcategory_id,
            confidence_score, match_type
        )
        VALUES %s;
        """,
        crosswalk_rows,
        page_size=2000,
    )
    dash_conn.commit()

    print("[2/4] Product category crosswalk stats:")
    for k, v in sorted(match_stats.items(), key=lambda x: -x[1]):
        print(f"  {k:18s}: {v:,}")

    dash_cur.execute("""
        SELECT pm.marketplace_name,
               COUNT(*) AS total_linked_pm,
               COUNT(pcc.cha_product_category_id) AS cha_mapped_pm
        FROM public.product_master pm
        LEFT JOIN ref_cha.product_category_crosswalk pcc ON pm.product_category_id = pcc.pcm_id
        GROUP BY 1
        ORDER BY 2 DESC;
    """)
    print("\n[3/4] Product master coverage mapped to CityHangaround page_product_categories:")
    for r in dash_cur.fetchall():
        print(f"  {r[0]:12s} | total: {r[1]:9,} | cha_mapped: {r[2]:9,}")

    if cha_conn:
        cha_conn.close()
    dash_conn.close()
    print("[4/4] Done.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build HBD product category crosswalk to CHA categories.")
    parser.add_argument("--sync-cha", action="store_true", help="Refresh ref_cha mirrors from live CityHangaround (read-only on CHA)")
    args = parser.parse_args()
    run(local_only=not args.sync_cha)
