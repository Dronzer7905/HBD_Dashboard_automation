BG-1.11: Direct business-to-product category mapping
==================================================

Owner: Bhargav
Date: 28 November 2026
PR base: lead/phase1-nav-reorganization

Requirement and finding
-----------------------

I aligned the mapper with Mukesh sir's clarification: business categories map to
product categories. Each approved link references product_category_master.id.
Individual products and SKUs are outside this mapping contract.

I found that the backend already stored category IDs, but CategoryMapper required
an unrelated pending platform source before it allowed approval. It then made
two separate saves, so a source-save failure could follow a successful category
association save. An empty source backlog also prevented direct category links.

I verified that backend/model/business_product_category_mapping.py is tracked in
the lead branch and this checkout. The untracked copy belongs to the older
HBD_BG_1_11 checkout; I left that checkout's pending work intact.

Delivered behavior
------------------

I replaced the source-dependent screen with direct business category/subcategory
selection and a searchable, paginated product category list. Selections survive
pagination and searches, with the existing limit of 100 categories per save.

I submit one POST /api/mapping/map-category request containing
business_category_id, business_subcategory_id, product_category_ids and the
existing mapping_type value carries_products. The backend validates and commits
the selected category links and their audit records in one transaction. Repeating
the same request skips existing links without duplicating audit records.

I added scope=associations to GET /api/mapping/categories. This loads the category
options without querying platform source mappings. The default scope=all retains
the existing source response. product_categories is the clearer category-list
key; product_service_categories remains an alias for existing clients.

I added association_granularity=category,
association_target_model=product_category_master and individual_product_mapping=false
to capabilities. Requests containing individual product/SKU fields receive HTTP
422 with code category_mapping_only before persistence.

I retained the installed relationship schema, required direct business
subcategory, hierarchy validation, Bearer authentication, approver permissions,
feature gates, duplicate handling and audit rollback behavior. Legacy source
mapping and auto-map endpoints remain available to existing API clients.

Validation
----------

I verified 83 SQLite mapping tests, 29 integration tests on an owned temporary
PostgreSQL instance, 10 frontend component tests and the production frontend build.
The temporary PostgreSQL server and its authentication files were removed by the
test runner. The frontend build reports the existing large-bundle advisory.

I added a frontend PR workflow for the component tests and production build. The
existing backend workflow covers mapping and ingestion regressions.

The component tests cover direct single-request approval with no raw sources,
search and cross-page selection, all business category pages, the legacy response
alias, the selection limit, parent changes, failed/invalid save responses,
disabled storage, stale responses and edits during a pending save.

Review and environment verification
----------------------------------

I have not verified the company database because access is still awaiting
restoration. I verified persistence against an isolated PostgreSQL database.
The company schema requires no migration for this fix.

Once access is restored, I will verify that the deployed mapping capabilities
enable associations, sign in with an existing configured approver, select a
business category and its direct subcategory, select product categories, and
save. I will confirm the selected category IDs and approver in
category_mapping.business_product_category_mappings and the corresponding audit
records. I will repeat the request to confirm that it reports existing mappings.

This fix is based directly on the lead branch and is independent of the open
BG-1.13 operational follow-up PR.
