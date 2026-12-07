"""Branch-aware hierarchy validation, matching, and conflict checks for HBD-CHA alignment."""

import re
import unicodedata


def normalize_label(value):
    """Normalize case, spacing, and punctuation for label/path comparison."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"\s*>\s*", " > ", text)
    text = re.sub(r"[^a-z0-9>\s]", " ", text)
    return " ".join(text.split())


def _leaf_name(row, name_key="name"):
    if row.get(name_key):
        return str(row[name_key]).strip()
    level = row.get("category_level") or 1
    if level >= 3 and row.get("child_category_name"):
        return str(row["child_category_name"]).strip()
    if level == 2 and row.get("subcategory_name"):
        return str(row["subcategory_name"]).strip()
    return str(row.get("category_name") or "").strip()


def build_and_validate_tree(
    rows,
    *,
    id_key="id",
    parent_key="parent_id",
    name_key="name",
    level_key=None,
    stored_path_key=None,
):
    """Build full paths from parent links and return (nodes_by_id, issues)."""
    by_id = {row[id_key]: dict(row) for row in rows}
    issues = []
    computed_paths = {}

    def resolve_path(node_id, stack=None):
        if node_id in computed_paths:
            return computed_paths[node_id]
        stack = stack or set()
        node = by_id[node_id]
        leaf = _leaf_name(node, name_key=name_key)
        parent_id = node.get(parent_key)
        if parent_id in (None, 0):
            path = leaf
            depth = 1
        elif parent_id in stack:
            issues.append(
                {
                    "id": node_id,
                    "issue": "cycle",
                    "detail": f"Cycle detected at parent_id={parent_id}",
                }
            )
            path = leaf
            depth = 1
        elif parent_id not in by_id:
            issues.append(
                {
                    "id": node_id,
                    "issue": "missing_parent",
                    "detail": f"parent_id={parent_id} not found",
                }
            )
            path = leaf
            depth = 1
        else:
            parent_path, parent_depth = resolve_path(parent_id, stack | {node_id})
            path = f"{parent_path} > {leaf}" if parent_path else leaf
            depth = parent_depth + 1
        computed_paths[node_id] = (path, depth)
        return path, depth

    nodes = {}
    for node_id, node in by_id.items():
        computed_path, depth = resolve_path(node_id)
        stored_path = str(node.get(stored_path_key) or "").strip() if stored_path_key else ""
        if stored_path and normalize_label(stored_path) != normalize_label(computed_path):
            issues.append(
                {
                    "id": node_id,
                    "issue": "inconsistent_path",
                    "detail": f"stored='{stored_path}' vs computed='{computed_path}'",
                }
            )
        if level_key and node.get(level_key) is not None:
            stored_level = int(node[level_key])
            # Allow 0-indexed roots (e.g. IndiaMART category_level=0) alongside 1-indexed roots
            if stored_level != depth and not (stored_level == 0 and depth == 1):
                issues.append(
                    {
                        "id": node_id,
                        "issue": "level_mismatch",
                        "detail": f"stored_level={node[level_key]} vs computed_depth={depth}",
                    }
                )
        enriched = dict(node)
        enriched["computed_path"] = computed_path
        enriched["effective_path"] = stored_path or computed_path
        enriched["leaf_name"] = _leaf_name(node, name_key=name_key)
        enriched["normalized_path"] = normalize_label(enriched["effective_path"])
        enriched["normalized_leaf"] = normalize_label(enriched["leaf_name"])
        nodes[node_id] = enriched

    return nodes, issues


def _is_descendant_or_self(cha_id, ancestor_cha_id, cha_nodes):
    """Return True when cha_id equals ancestor_cha_id or descends from it."""
    current = cha_id
    visited = set()
    while current not in (None, 0) and current not in visited:
        if current == ancestor_cha_id:
            return True
        visited.add(current)
        node = cha_nodes.get(current)
        current = node.get("parent_id") if node else None
    return False


def check_parent_branch_conflict(
    hbd_id, cha_id, hbd_nodes, cha_nodes, approved_by_hbd_id
):
    """Verify that cha_id belongs to the branch of any approved HBD parent."""
    if cha_id is None:
        return None
    hbd_node = hbd_nodes.get(hbd_id)
    if not hbd_node:
        return None
    parent_id = hbd_node.get("parent_id")
    visited = set()
    while parent_id not in (None, 0) and parent_id not in visited:
        visited.add(parent_id)
        approved_parent_cha_id = approved_by_hbd_id.get(parent_id)
        if approved_parent_cha_id is not None:
            if not _is_descendant_or_self(cha_id, approved_parent_cha_id, cha_nodes):
                parent_cha = cha_nodes.get(approved_parent_cha_id, {})
                target_cha = cha_nodes.get(cha_id, {})
                return {
                    "parent_hbd_id": parent_id,
                    "approved_parent_cha_id": approved_parent_cha_id,
                    "approved_parent_cha_path": parent_cha.get("effective_path") or "",
                    "target_cha_id": cha_id,
                    "target_cha_path": target_cha.get("effective_path") or "",
                    "message": (
                        f"Target CHA category {cha_id} is outside approved parent branch "
                        f"{approved_parent_cha_id} ({parent_cha.get('effective_path') or 'unknown'})."
                    ),
                }
            return None
        parent_node = hbd_nodes.get(parent_id)
        parent_id = parent_node.get("parent_id") if parent_node else None
    return None


def suggest_candidates(hbd_node, cha_nodes, approved_by_hbd_id, limit=5):
    """Generate branch-aware CHA candidates for one HBD category node."""
    norm_path = hbd_node["normalized_path"]
    norm_leaf = hbd_node["normalized_leaf"]
    parent_id = hbd_node.get("parent_id")
    approved_parent_cha_id = approved_by_hbd_id.get(parent_id) if parent_id else None

    exact_path_matches = []
    parent_narrowed = []
    leaf_matches = []

    for cha in cha_nodes.values():
        if cha["normalized_path"] == norm_path:
            exact_path_matches.append((1.0, "full_path", cha))
        elif (
            approved_parent_cha_id is not None
            and _is_descendant_or_self(cha["id"], approved_parent_cha_id, cha_nodes)
            and cha["normalized_leaf"] == norm_leaf
        ):
            parent_narrowed.append((0.95, "verified_parent_leaf", cha))
        elif cha["normalized_leaf"] == norm_leaf:
            leaf_matches.append((0.75, "leaf_only", cha))

    if exact_path_matches:
        ranked = exact_path_matches
        needs_review = len(exact_path_matches) > 1
    elif parent_narrowed:
        ranked = parent_narrowed
        needs_review = len(parent_narrowed) > 1
    else:
        ranked = leaf_matches
        # Repeated leaf without a reliable parent branch must stay in review.
        needs_review = len(leaf_matches) > 1 or (
            len(leaf_matches) == 1 and not parent_id and ">" not in (hbd_node.get("effective_path") or "")
        )

    candidates = [
        {
            "cha_product_category_id": cha["id"],
            "name": cha["leaf_name"],
            "category_path": cha["effective_path"],
            "score": score,
            "match_reason": reason,
        }
        for score, reason, cha in ranked[:limit]
    ]
    return {
        "candidates": candidates,
        "needs_review": needs_review,
    }


def detect_alignment_drift(hbd_nodes, cha_nodes, alignment_rows, sample_limit=25):
    """Compare HBD categories, CHA categories, and alignment rows without mutating DB."""
    by_hbd_id = {int(row["hbd_product_category_id"]): dict(row) for row in alignment_rows}
    approved_by_hbd_id = {
        hbd_id: int(row["cha_product_category_id"])
        for hbd_id, row in by_hbd_id.items()
        if row.get("alignment_status") == "matched" and row.get("cha_product_category_id") is not None
    }

    # Index CHA nodes by normalized_path and normalized_leaf for O(1) lookup
    cha_by_path = {}
    cha_by_leaf = {}
    for cha in cha_nodes.values():
        cha_by_path.setdefault(cha["normalized_path"], []).append(cha)
        cha_by_leaf.setdefault(cha["normalized_leaf"], []).append(cha)

    broken_targets = []
    for hbd_id, row in by_hbd_id.items():
        cha_id = row.get("cha_product_category_id")
        if row.get("alignment_status") == "matched" and cha_id is not None and int(cha_id) not in cha_nodes:
            broken_targets.append({
                "hbd_product_category_id": hbd_id,
                "cha_product_category_id": int(cha_id),
                "hbd_category_path": (hbd_nodes.get(hbd_id) or {}).get("effective_path", ""),
                "issue": "missing_cha_target",
            })

    unmapped_count = 0
    auto_match_ready = []
    needs_review = []
    for hbd_id, hbd_node in hbd_nodes.items():
        if hbd_id in by_hbd_id and by_hbd_id[hbd_id].get("alignment_status") == "matched":
            continue
        unmapped_count += 1
        if len(auto_match_ready) >= sample_limit and len(needs_review) >= sample_limit:
            continue

        norm_path = hbd_node["normalized_path"]
        norm_leaf = hbd_node["normalized_leaf"]
        parent_id = hbd_node.get("parent_id")
        approved_parent_cha_id = approved_by_hbd_id.get(parent_id) if parent_id else None

        exact = cha_by_path.get(norm_path, [])
        leaf_pool = cha_by_leaf.get(norm_leaf, [])
        narrowed = (
            [c for c in leaf_pool if _is_descendant_or_self(c["id"], approved_parent_cha_id, cha_nodes)]
            if approved_parent_cha_id is not None and not exact
            else []
        )

        if exact:
            cands = [{"cha_product_category_id": c["id"], "name": c["leaf_name"], "category_path": c["effective_path"], "score": 1.0, "match_reason": "full_path"} for c in exact[:3]]
            ambiguous = len(exact) > 1
        elif narrowed:
            cands = [{"cha_product_category_id": c["id"], "name": c["leaf_name"], "category_path": c["effective_path"], "score": 0.95, "match_reason": "verified_parent_leaf"} for c in narrowed[:3]]
            ambiguous = len(narrowed) > 1
        else:
            cands = [{"cha_product_category_id": c["id"], "name": c["leaf_name"], "category_path": c["effective_path"], "score": 0.75, "match_reason": "leaf_only"} for c in leaf_pool[:3]]
            ambiguous = len(leaf_pool) > 1 or (len(leaf_pool) == 1 and not parent_id and ">" not in (hbd_node.get("effective_path") or ""))

        if cands and not ambiguous and len(auto_match_ready) < sample_limit:
            auto_match_ready.append({
                "hbd_product_category_id": hbd_id,
                "marketplace_name": hbd_node.get("marketplace_name"),
                "hbd_category_path": hbd_node.get("effective_path"),
                "suggested": cands[0],
            })
        elif cands and ambiguous and len(needs_review) < sample_limit:
            needs_review.append({
                "hbd_product_category_id": hbd_id,
                "marketplace_name": hbd_node.get("marketplace_name"),
                "hbd_category_path": hbd_node.get("effective_path"),
                "candidates": cands,
            })

    return {
        "total_hbd_categories": len(hbd_nodes),
        "total_cha_categories": len(cha_nodes),
        "matched_count": len(approved_by_hbd_id),
        "unmapped_count": unmapped_count,
        "broken_target_count": len(broken_targets),
        "broken_targets": broken_targets[:sample_limit],
        "auto_match_ready_sample": auto_match_ready,
        "needs_review_sample": needs_review,
    }
