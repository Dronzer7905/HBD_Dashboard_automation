import os
import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn, nsdecls

def create_document():
    doc = docx.Document()

    # Page setup - 1 inch margins
    sections = doc.sections
    for section in sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.9)
        section.right_margin = Inches(0.9)

    # Palette
    COLOR_PRIMARY = RGBColor(30, 58, 138)     # Navy #1E3A8A
    COLOR_SECONDARY = RGBColor(13, 148, 136)  # Teal #0D9488
    COLOR_TEXT = RGBColor(30, 41, 59)         # Slate 800 #1E293B
    COLOR_MUTED = RGBColor(100, 116, 139)     # Slate 500 #64748B
    HEX_HEADER_BG = "1E3A8A"
    HEX_LIGHT_BG = "F1F5F9"
    HEX_BORDER = "CBD5E1"

    def set_cell_background(cell, hex_color):
        shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
        cell._tc.get_or_add_tcPr().append(shading)

    def set_cell_margins(cell, top=100, bottom=100, left=150, right=150):
        tcPr = cell._tc.get_or_add_tcPr()
        tcMar = parse_xml(f'<w:tcMar {nsdecls("w")}><w:top w:w="{top}" w:type="dxa"/><w:bottom w:w="{bottom}" w:type="dxa"/><w:left w:w="{left}" w:type="dxa"/><w:right w:w="{right}" w:type="dxa"/></w:tcMar>')
        tcPr.append(tcMar)

    # --- Document Header ---
    title_p = doc.add_paragraph()
    title_p.paragraph_format.space_before = Pt(0)
    title_p.paragraph_format.space_after = Pt(4)
    run_title = title_p.add_run("HBD Internal Category Mapping System")
    run_title.font.name = "Calibri"
    run_title.font.size = Pt(24)
    run_title.font.bold = True
    run_title.font.color.rgb = COLOR_PRIMARY

    sub_p = doc.add_paragraph()
    sub_p.paragraph_format.space_before = Pt(0)
    sub_p.paragraph_format.space_after = Pt(16)
    run_sub = sub_p.add_run("Architecture Guide, Database Schema & Chirag's Task Specification for the Category Audit Report")
    run_sub.font.name = "Calibri"
    run_sub.font.size = Pt(13)
    run_sub.font.color.rgb = COLOR_SECONDARY

    # Metadata Card
    meta_table = doc.add_table(rows=2, cols=2)
    meta_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_table.autofit = False

    meta_data = [
        [("Document Version:", " 1.0 (Engineering & Analytics)"), ("Target Assignee:", " Chirag (Independent Task Owner)")],
        [("System Scope:", " Internal HBD Taxonomy & Data Layer"), ("Related Repos/PRs:", " lead/phase1-integrated-ingestion-mapping (PR BG-1.11)")]
    ]

    for r_idx, row in enumerate(meta_table.rows):
        for c_idx, cell in enumerate(row.cells):
            set_cell_background(cell, HEX_LIGHT_BG)
            set_cell_margins(cell, top=80, bottom=80, left=120, right=120)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            label, val = meta_data[r_idx][c_idx]
            r1 = p.add_run(label)
            r1.font.bold = True
            r1.font.size = Pt(9.5)
            r1.font.color.rgb = COLOR_PRIMARY
            r2 = p.add_run(val)
            r2.font.size = Pt(9.5)
            r2.font.color.rgb = COLOR_TEXT

    doc.add_paragraph().paragraph_format.space_after = Pt(8)

    # Helper: Section Heading
    def add_heading_1(text):
        h = doc.add_paragraph()
        h.paragraph_format.space_before = Pt(16)
        h.paragraph_format.space_after = Pt(6)
        h.paragraph_format.keep_with_next = True
        r = h.add_run(text)
        r.font.name = "Calibri"
        r.font.size = Pt(15)
        r.font.bold = True
        r.font.color.rgb = COLOR_PRIMARY
        return h

    def add_heading_2(text):
        h = doc.add_paragraph()
        h.paragraph_format.space_before = Pt(10)
        h.paragraph_format.space_after = Pt(4)
        h.paragraph_format.keep_with_next = True
        r = h.add_run(text)
        r.font.name = "Calibri"
        r.font.size = Pt(12)
        r.font.bold = True
        r.font.color.rgb = COLOR_SECONDARY
        return h

    def add_body(text, bold_prefix=None, space_after=4):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(space_after)
        p.paragraph_format.line_spacing = 1.15
        if bold_prefix:
            r_pre = p.add_run(bold_prefix)
            r_pre.font.name = "Calibri"
            r_pre.font.size = Pt(10.5)
            r_pre.font.bold = True
            r_pre.font.color.rgb = COLOR_TEXT
        r = p.add_run(text)
        r.font.name = "Calibri"
        r.font.size = Pt(10.5)
        r.font.color.rgb = COLOR_TEXT
        return p

    def add_bullet(text, bold_prefix=None):
        p = doc.add_paragraph(style='List Bullet')
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.15
        if bold_prefix:
            r_pre = p.add_run(bold_prefix)
            r_pre.font.name = "Calibri"
            r_pre.font.size = Pt(10)
            r_pre.font.bold = True
            r_pre.font.color.rgb = COLOR_TEXT
        r = p.add_run(text)
        r.font.name = "Calibri"
        r.font.size = Pt(10)
        r.font.color.rgb = COLOR_TEXT
        return p

    def add_code_block(code_text):
        tbl = doc.add_table(rows=1, cols=1)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        cell = tbl.cell(0, 0)
        set_cell_background(cell, "F8FAFC")
        set_cell_margins(cell, top=100, bottom=100, left=150, right=150)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.05
        r = p.add_run(code_text)
        r.font.name = "Consolas"
        r.font.size = Pt(9)
        r.font.color.rgb = RGBColor(15, 23, 42)
        doc.add_paragraph().paragraph_format.space_after = Pt(4)

    # --- Section 1: Executive Overview ---
    add_heading_1("1. Executive Overview & Purpose")
    add_body(
        "In our internal HBD data platform, business listings and e-commerce catalogs are scraped from numerous distinct external platforms (such as BigBasket, Blinkit, Zepto, DMart, IndiaMart, Amazon, Flipkart, JioMart, and Google Maps). Each platform names and structures its categories differently—for instance, one platform writes 'Beverages > Cold Drinks' while another writes 'Soft Drinks & Sodas'."
    )
    add_body(
        "To unify this data into a standardized catalog, the lead engineer and Bhargav engineered an internal category mapping engine. Chirag's primary task is to generate a comprehensive 'Category Mapping & Taxonomy Audit Report' that evaluates mapping coverage, highlights unmapped bottlenecks, and checks data consistency across all platforms."
    )

    # --- Section 2: System Architecture ---
    add_heading_1("2. System Architecture: The 3-Tier Mapping Pipeline")
    add_body(
        "The internal category mapping engine operates across three clearly isolated architectural tiers:"
    )

    add_bullet("Raw categories are scraped from external marketplaces and business directories into dedicated source tables (e.g., product_category_master, zepto, dmart_categories, flipkart_db_mapping, item_data).", "Tier 1: Source Platforms & Ingestion — ")
    add_bullet("A unified bridge table that links each distinct raw (platform, category, subcategory) string to a master category, recording lifecycle status (PENDING, AUTO_MAPPED, MANUALLY_MAPPED, UNMAPPED) and confidence score (0.0 to 1.0).", "Tier 2: The Bridge Layer (platform_category_mapping) — ")
    add_bullet("The standardized taxonomy tree (L1, L2, L3) with canonical hierarchy paths, supported by business_product_category_mappings which links business types (e.g., Pharmacy) to carried product categories.", "Tier 3: Master Canonical Taxonomy (master_categories) — ")

    # --- Section 3: Key Database Tables ---
    add_heading_1("3. Core Database Tables & Data Dictionary")
    add_body("Chirag will extract and aggregate data from the following tables located in the PostgreSQL database (testpostgrey on port 15432):")

    add_heading_2("Table A: platform_category_mapping (The Central Bridge)")
    add_body(
        "This is the single most critical table for Chirag's report. It maintains exactly one row per unique scraped category from each platform."
    )

    schema_table = doc.add_table(rows=7, cols=3)
    schema_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    headers = ["Column Name", "Data Type / Constraints", "Description & Business Meaning"]
    for idx, text_h in enumerate(headers):
        cell = schema_table.cell(0, idx)
        set_cell_background(cell, HEX_HEADER_BG)
        set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
        p = cell.paragraphs[0]
        r = p.add_run(text_h)
        r.font.name = "Calibri"
        r.font.size = Pt(9.5)
        r.font.bold = True
        r.font.color.rgb = RGBColor(255, 255, 255)

    fields_data = [
        ("platform_name", "VARCHAR(100), NOT NULL", "Source platform (e.g., BigBasket, Blinkit, Zepto, DMart, IndiaMart, Amazon, Flipkart, JioMart)"),
        ("platform_category_raw", "VARCHAR(255), NOT NULL", "Exact raw category string scraped from the platform"),
        ("platform_subcategory_raw", "VARCHAR(255), NULLABLE", "Subcategory string scraped (nullable)"),
        ("master_category_id", "INTEGER, FK to master_categories.id", "Standardized master category ID. NULL if pending/unmapped"),
        ("mapping_status", "VARCHAR(30), DEFAULT 'PENDING'", "Lifecycle state: PENDING, AUTO_MAPPED, MANUALLY_MAPPED, or UNMAPPED"),
        ("confidence_score", "FLOAT (0.0 to 1.0)", "Algorithmic match confidence (1.0 = exact, 0.95 = synonym, 0.8+ = fuzzy)")
    ]

    for r_idx, row_data in enumerate(fields_data, start=1):
        bg = HEX_LIGHT_BG if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row_data):
            cell = schema_table.cell(r_idx, c_idx)
            set_cell_background(cell, bg)
            set_cell_margins(cell, top=60, bottom=60, left=100, right=100)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(val)
            r.font.name = "Calibri"
            r.font.size = Pt(9)
            if c_idx == 0:
                r.font.bold = True
            r.font.color.rgb = COLOR_TEXT

    doc.add_paragraph().paragraph_format.space_after = Pt(6)

    add_heading_2("Table B: master_categories (Standard Canonical Taxonomy)")
    add_bullet("id: Primary Key.", "Primary Key: ")
    add_bullet("name: Human-readable standard name (e.g., 'Dairy & Breakfast').", "Name: ")
    add_bullet("parent_id: Self-referencing FK pointing to parent category (NULL for Root/L1 categories).", "Hierarchy: ")
    add_bullet("path: Full breadcrumb string (e.g., 'Food & Grocery > Dairy & Breakfast > Milk & Cream').", "Path Breadcrumb: ")
    add_bullet("level: Integer depth (1 = Root/L1, 2 = Subcategory L2, 3 = Item Category L3).", "Taxonomy Level: ")

    add_heading_2("Table C: category_mapping_history (Audit Trail)")
    add_body("Every action (creation, automatic match, admin approval, re-map) is logged with timestamp, user ID, old value, new value, and confidence score before/after.")

    add_heading_2("Table D: category_mapping_synonyms (Synonym Dictionary)")
    add_body("Maintains synonym pairs (e.g., raw 'Aerated Drinks' -> canonical 'Soft Drinks') to power high-confidence auto-matching.")

    # --- Section 4: Matching Logic ---
    add_heading_1("4. Matching Algorithm & Lifecycle Logic")
    add_body("The auto-mapper engine (category_sync_service.py) applies non-AI deterministic heuristics in order of strictness:")
    add_bullet("Source string is normalized (lowercased, punctuation collapsed, NFKC Unicode normalized). If normalized string equals normalized master category, confidence is set to 1.00.", "1. Exact Normalized Match — ")
    add_bullet("If a match is found in category_mapping_synonyms, confidence is set to 0.95.", "2. Predefined Synonym Lookup — ")
    add_bullet("Word overlap and containment with word-boundary checks set confidence between 0.85 and 0.90.", "3. Substring & Word Containment — ")
    add_bullet("Bounded dynamic programming Levenshtein distance calculation. Candidates below 0.80 similarity are discarded and marked PENDING for manual review.", "4. Fuzzy Levenshtein Distance — ")

    # --- Section 5: Chirag's Exact Task Assignment ---
    add_heading_1("5. Chirag's Task Assignment: Category Audit Report")
    add_body(
        "Chirag is tasked with authoring the 'HBD Category Mapping & Taxonomy Audit Report' (delivered in Excel or Word). His report must be structured into four concrete sections:"
    )

    add_bullet("A table listing all 8 platforms, total raw categories discovered, count of manually mapped, auto-mapped, and pending/unmapped, plus overall mapping coverage percentage.", "Section 1: Per-Platform Mapping Coverage — ")
    add_bullet("Distribution of mappings across confidence bands: High (0.95-1.00), Medium (0.80-0.94), Low (<0.80), and Pending (0.0).", "Section 2: Confidence Score Tiering — ")
    add_bullet("Top 50 unmapped raw category strings with highest frequency or commercial importance requiring manual review.", "Section 3: Priority Unmapped Backlog — ")
    add_bullet("Count of master categories by hierarchy level (L1, L2, L3) to verify taxonomy balance and detect orphan nodes.", "Section 4: Master Taxonomy Tree Health — ")

    # --- Section 6: Ready-to-Run SQL Queries ---
    add_heading_1("6. Ready-to-Run SQL Queries for Chirag")
    add_body("Chirag can run these queries directly in PostgreSQL (testpostgrey on port 15432) or pgAdmin:")

    add_heading_2("Query 1: Platform Summary & Coverage Percentage")
    add_code_block("""SELECT 
    platform_name,
    COUNT(*) AS total_raw_categories,
    COUNT(CASE WHEN mapping_status = 'MANUALLY_MAPPED' THEN 1 END) AS manually_mapped,
    COUNT(CASE WHEN mapping_status = 'AUTO_MAPPED' THEN 1 END) AS auto_mapped,
    COUNT(CASE WHEN mapping_status IN ('PENDING', 'UNMAPPED') THEN 1 END) AS pending_or_unmapped,
    ROUND(
        (COUNT(CASE WHEN mapping_status IN ('MANUALLY_MAPPED', 'AUTO_MAPPED') THEN 1 END)::numeric / COUNT(*)::numeric) * 100, 
        2
    ) AS mapping_coverage_pct
FROM platform_category_mapping
WHERE is_active = TRUE
GROUP BY platform_name
ORDER BY total_raw_categories DESC;""")

    add_heading_2("Query 2: Confidence Tier Breakdown")
    add_code_block("""SELECT 
    CASE 
        WHEN confidence_score >= 0.95 THEN '1. High Confidence (0.95 - 1.00)'
        WHEN confidence_score >= 0.80 THEN '2. Medium Confidence (0.80 - 0.94)'
        WHEN confidence_score > 0.00 THEN '3. Low Confidence (< 0.80)'
        ELSE '4. Zero / Unscored (Pending)'
    END AS confidence_tier,
    COUNT(*) AS mapping_count,
    ROUND((COUNT(*)::numeric / SUM(COUNT(*)) OVER()::numeric) * 100, 2) AS percentage_of_total
FROM platform_category_mapping
WHERE is_active = TRUE
GROUP BY 1
ORDER BY 1;""")

    add_heading_2("Query 3: Top 50 Priority Unmapped Categories")
    add_code_block("""SELECT 
    platform_name,
    platform_category_raw,
    platform_subcategory_raw,
    mapping_status,
    created_at
FROM platform_category_mapping
WHERE is_active = TRUE 
  AND mapping_status IN ('PENDING', 'UNMAPPED')
ORDER BY platform_name, platform_category_raw
LIMIT 50;""")

    add_heading_2("Query 4: Master Categories Tree Depth Breakdown")
    add_code_block("""SELECT 
    level,
    COUNT(*) AS total_categories,
    COUNT(CASE WHEN is_active = TRUE THEN 1 END) AS active_categories,
    COUNT(CASE WHEN is_active = FALSE THEN 1 END) AS inactive_categories
FROM master_categories
GROUP BY level
ORDER BY level;""")

    # --- Section 7: API & UI Verification Endpoints ---
    add_heading_1("7. Local API & UI References")
    add_body("If Chirag prefers JSON exports or wants to visually inspect mappings in the dashboard:")
    add_bullet("http://localhost:8001/api/category-mapping/stats — Per-platform mapping counts and percentages.", "GET ")
    add_bullet("http://localhost:8001/api/category-mapping/pending?limit=100 — Live list of pending unmapped entries.", "GET ")
    add_bullet("http://localhost:8001/api/category-mapping/history?limit=50 — Audit log of recent mapping changes.", "GET ")
    add_bullet("http://localhost:5173/mapping/categories — Interactive Category Mapper UI.", "UI Dashboard: ")
    add_bullet("http://localhost:5173/mapping/studio — Master Taxonomy Studio UI.", "UI Studio: ")

    # Save
    out_path = r"c:\Users\Dronzer\Desktop\HBD_Dashboard_automation\HBD_Internal_Category_Mapping_Architecture_and_Task_Guide_Chirag.docx"
    doc.save(out_path)
    print(f"Document successfully created at: {out_path}")

if __name__ == "__main__":
    create_document()
