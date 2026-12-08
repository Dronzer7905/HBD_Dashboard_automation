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


def _bounded_similarity(left, right):
    """Return 1 - Levenshtein distance / max length when >= 0.80, else None."""
    size = max(len(left), len(right))
    if not size:
        return 1.0
    budget = size // 5
    if abs(len(left) - len(right)) > budget:
        return None
    if left == right:
        return 1.0
    previous = {j: j for j in range(min(len(right), budget) + 1)}
    for i, char in enumerate(left, 1):
        current = {0: i} if i <= budget else {}
        for j in range(max(1, i - budget), min(len(right), i + budget) + 1):
            cost = 0 if char == right[j - 1] else 1
            best = budget + 1
            if j in previous:
                best = min(best, previous[j] + 1)
            if j - 1 in current:
                best = min(best, current[j - 1] + 1)
            if j - 1 in previous:
                best = min(best, previous[j - 1] + cost)
            if best <= budget:
                current[j] = best
        previous = current
        if not previous:
            return None
    distance = previous.get(len(right))
    if distance is None:
        return None
    score = 1.0 - (distance / size)
    return round(score, 4) if score >= 0.8 else None


def _plural_variants(label):
    """Return normalized singular/plural variants for a category label."""
    variants = {label}
    if not label:
        return variants
    if label.endswith("ies") and len(label) > 3:
        variants.add(label[:-3] + "y")
    elif label.endswith("y") and len(label) > 2:
        variants.add(label[:-1] + "ies")
    if label.endswith("es") and len(label) > 3:
        variants.add(label[:-2])
    if label.endswith("s") and len(label) > 2:
        variants.add(label[:-1])
    else:
        variants.add(label + "s")
    return variants


def _build_cha_index(cha_nodes):
    by_path = {}
    by_leaf = {}
    by_len = {}
    for cha in cha_nodes.values():
        by_path.setdefault(cha["normalized_path"], []).append(cha)
        by_leaf.setdefault(cha["normalized_leaf"], []).append(cha)
        by_len.setdefault(len(cha["normalized_leaf"]), []).append(cha)
    return {"by_path": by_path, "by_leaf": by_leaf, "by_len": by_len}


def _match_node(hbd_node, cha_nodes, cha_index, approved_by_hbd_id, synonyms=None, limit=5, include_fuzzy=True):
    """4-tier branch-aware matcher combining exact path, parent narrowing, synonyms/plurals, and fuzzy."""
    norm_path = hbd_node["normalized_path"]
    norm_leaf = hbd_node["normalized_leaf"]
    parent_id = hbd_node.get("parent_id")
    approved_parent_cha_id = approved_by_hbd_id.get(parent_id) if parent_id else None
    synonyms = synonyms or {}

    # Tier 1: Exact normalized full path
    exact = cha_index["by_path"].get(norm_path, [])
    if exact:
        return {
            "candidates": [
                {
                    "cha_product_category_id": c["id"],
                    "name": c["leaf_name"],
                    "category_path": c["effective_path"],
                    "score": 1.0,
                    "match_reason": "full_path",
                }
                for c in exact[:limit]
            ],
            "needs_review": len(exact) > 1,
        }

    # Build candidate pool from exact leaf, plural variants, and synonym lookup
    lookup_keys = _plural_variants(norm_leaf)
    syn_target = synonyms.get(norm_leaf)
    if syn_target:
        lookup_keys.update(_plural_variants(syn_target))

    leaf_pool = []
    seen_ids = set()
    for key in lookup_keys:
        for c in cha_index["by_leaf"].get(key, []):
            if c["id"] not in seen_ids:
                seen_ids.add(c["id"])
                leaf_pool.append((c, key == norm_leaf))

    # Tier 2: Verified parent branch narrowing
    if approved_parent_cha_id is not None and leaf_pool:
        narrowed = [
            (c, is_exact)
            for c, is_exact in leaf_pool
            if _is_descendant_or_self(c["id"], approved_parent_cha_id, cha_nodes)
        ]
        if narrowed:
            return {
                "candidates": [
                    {
                        "cha_product_category_id": c["id"],
                        "name": c["leaf_name"],
                        "category_path": c["effective_path"],
                        "score": 0.95 if is_exact else 0.92,
                        "match_reason": "verified_parent_leaf" if is_exact else "verified_parent_variant",
                    }
                    for c, is_exact in narrowed[:limit]
                ],
                "needs_review": len(narrowed) > 1,
            }

    # Tier 3: Unique leaf / plural / synonym match (when not an unparented single-word label)
    if leaf_pool:
        is_unparented_single = (
            len(leaf_pool) == 1
            and not parent_id
            and ">" not in (hbd_node.get("effective_path") or "")
        )
        is_exact_only = len(leaf_pool) == 1 and leaf_pool[0][1]
        score = 0.92 if is_exact_only else 0.90
        if len(leaf_pool) > 1:
            score = 0.75
        return {
            "candidates": [
                {
                    "cha_product_category_id": c["id"],
                    "name": c["leaf_name"],
                    "category_path": c["effective_path"],
                    "score": score,
                    "match_reason": "unique_leaf" if len(leaf_pool) == 1 else "leaf_only",
                }
                for c, _ in leaf_pool[:limit]
            ],
            "needs_review": len(leaf_pool) > 1 or is_unparented_single,
        }

    # Tier 4: Bounded Levenshtein (>= 0.80) on length-compatible CHA leaves (always review)
    fuzzy_matches = []
    if include_fuzzy and len(norm_leaf) >= 4:
        budget = len(norm_leaf) // 5
        for target_len in range(max(4, len(norm_leaf) - budget), len(norm_leaf) + budget + 1):
            for c in cha_index["by_len"].get(target_len, []):
                sim = _bounded_similarity(norm_leaf, c["normalized_leaf"])
                if sim is not None:
                    fuzzy_matches.append((sim, c))
        fuzzy_matches.sort(key=lambda pair: (-pair[0], pair[1]["id"]))

    return {
        "candidates": [
            {
                "cha_product_category_id": c["id"],
                "name": c["leaf_name"],
                "category_path": c["effective_path"],
                "score": sim,
                "match_reason": "fuzzy_levenshtein",
            }
            for sim, c in fuzzy_matches[:limit]
        ],
        "needs_review": bool(fuzzy_matches),
    }


def suggest_candidates(hbd_node, cha_nodes, approved_by_hbd_id, limit=5, synonyms=None):
    """Generate branch-aware CHA candidates for one HBD category node."""
    cha_index = _build_cha_index(cha_nodes)
    return _match_node(hbd_node, cha_nodes, cha_index, approved_by_hbd_id, synonyms=synonyms, limit=limit)


def detect_alignment_drift(hbd_nodes, cha_nodes, alignment_rows, sample_limit=25, synonyms=None, include_fuzzy=True):
    """Compare HBD categories, CHA categories, and alignment rows without mutating DB."""
    by_hbd_id = {int(row["hbd_product_category_id"]): dict(row) for row in alignment_rows}
    approved_by_hbd_id = {
        hbd_id: int(row["cha_product_category_id"])
        for hbd_id, row in by_hbd_id.items()
        if row.get("alignment_status") == "matched" and row.get("cha_product_category_id") is not None
    }

    cha_index = _build_cha_index(cha_nodes)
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

        result = _match_node(
            hbd_node, cha_nodes, cha_index, approved_by_hbd_id, synonyms=synonyms, limit=3, include_fuzzy=include_fuzzy
        )
        cands = result["candidates"]
        if cands and not result["needs_review"] and len(auto_match_ready) < sample_limit:
            auto_match_ready.append({
                "hbd_product_category_id": hbd_id,
                "marketplace_name": hbd_node.get("marketplace_name"),
                "hbd_category_path": hbd_node.get("effective_path"),
                "suggested": cands[0],
            })
        elif cands and result["needs_review"] and len(needs_review) < sample_limit:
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
