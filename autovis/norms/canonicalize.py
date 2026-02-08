from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import re

from autovis.kg.neo4j_connector import KGConstraint, MetaModelConnector
from autovis.generation.models import QueryPlan


@dataclass
class CanonicalNorm:
    norm_id: str
    title: str
    severity: Optional[str]  # must/should/may (best-effort)
    scope: Optional[str]     # class or attribute tag (best-effort)
    condition: Optional[str]
    requirement: Optional[str]
    check_hint: Optional[str]
    raw: Dict[str, Any]


_SEVERITY_PATTERNS = [
    ("must", re.compile(r"\bmust\b", re.I)),
    ("should", re.compile(r"\bshould\b", re.I)),
    ("may", re.compile(r"\bmay\b", re.I)),
    ("shall", re.compile(r"\bshall\b", re.I)),
    ("forbidden", re.compile(r"\bshall\s+not\b|\bmust\s+not\b|\bforbidden\b", re.I)),
]


def _guess_severity(text: str) -> Optional[str]:
    if not text:
        return None
    for sev, pat in _SEVERITY_PATTERNS:
        if pat.search(text):
            return sev
    return None


def canonicalize(con: KGConstraint) -> CanonicalNorm:
    # Minimal, non-destructive canonicalization.
    title = (con.title or con.cid or con.norm_id).strip()

    raw_text = " ".join([str(con.title or ""), str(con.expression or ""), str(con.value or "")]).strip()
    severity = _guess_severity(raw_text)

    # scope best-effort: if constraint node constrains something, keep its IRI; else use applies_to_class tag
    scope = con.applies_to_class or con.constrains

    # heuristic split: treat expression as requirement; condition unknown
    requirement = None
    condition = None
    check_hint = None

    if con.expression:
        requirement = con.expression.strip()
        # hint: look for comparison
        if any(op in con.expression for op in ["<=", ">=", "<", ">", "=", "->size()", "size()", "notEmpty"]):
            check_hint = "expression"
    elif con.value is not None:
        requirement = f"value == {con.value}"

    if con.scope_path:
        condition = " / ".join(con.scope_path)

    raw = {
        "cid": con.cid,
        "constraint_type": con.constraint_type,
        "id_type": con.id_type,
        "is_active": con.is_active,
        "expression": con.expression,
        "value": con.value,
        "scope_path": con.scope_path,
        "targets": con.targets,
        "references": con.references,
        "section_iri": con.section_iri,
        "applies_to_class": con.applies_to_class,
        "constrains": con.constrains,
    }
    return CanonicalNorm(
        norm_id=con.norm_id,
        title=title,
        severity=severity,
        scope=scope,
        condition=condition,
        requirement=requirement,
        check_hint=check_hint,
        raw=raw
    )

# -------------------------
# NEW: selection + ranking
# -------------------------

def _safe_lower(x: Any) -> str:
    try:
        return str(x or "").lower()
    except Exception:
        return ""

def _xml_tag_to_camel_lower(tag: str) -> str:
    """将 XML-TAG-NAME 转为 camelCase 的小写形式，用于 IRI 子串匹配。
    例如: 'R-PORT-PROTOTYPE' → 'rportprototype'
    """
    tag = (tag or "").strip()
    if not tag:
        return ""
    import re
    parts = re.split(r"[-_\s]+", tag)
    parts = [p for p in parts if p]
    return "".join(p.lower() for p in parts)
def _extract_target_class_names(targets: Any) -> set:
    """从 KGConstraint.targets 提取目标类名集合。
    targets 可能是 JSON 字符串或已解析的 list。
    """
    if not targets:
        return set()
    import json
    items = targets
    if isinstance(targets, str):
        try:
            items = json.loads(targets)
        except Exception:
            return set()
    if not isinstance(items, list):
        return set()
    names = set()
    for item in items:
        if isinstance(item, dict):
            name = item.get("targetEntityName") or ""
            if name:
                names.add(name)
                # 也加入 xml_tag 格式的变体（如果元模型名是 CamelCase）
                import re
                # CamelCase → HYPHEN-UPPER: RPortPrototype → R-PORT-PROTOTYPE
                hyphenated = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '-', name).upper()
                names.add(hyphenated)
    return names

def _score_constraint(con: KGConstraint, plan: QueryPlan, context: Optional[Dict[str, Any]] = None) -> float:
    """
    v3 评分：增加两个关键信号
    1) class_relevance: applies_to_class / constrains IRI 是否匹配当前查询的 class_tags
    2) hop_distance penalty: 继承链越远的约束分数越低
    """
    score = 0.0
    ctx = context or {}

    # ---- 原有信号（保留） ----

    # active first
    if con.is_active is True:
        score += 1.5
    elif con.is_active is False:
        score -= 2.0

    # id_type preference
    id_type = (con.id_type or "other").strip()
    id_pref = list(getattr(plan, "id_type_preference", None) or [])
    if id_type in id_pref:
        score += 5.0 - float(id_pref.index(id_type)) * 0.5
    else:
        score += 0.2

    # constraint_type priority
    ctype = (con.constraint_type or "other").strip()
    ctype_pref = list(getattr(plan, "constraint_type_priority", None) or [])
    profile = (getattr(plan, "profile", None) or "").strip().lower()
    if profile == "compliance_check" and "definition" in ctype_pref:
        ctype_pref = [x for x in ctype_pref if x != "definition"] + ["definition"]

    if ctype in ctype_pref:
        score += 6.0 - float(ctype_pref.index(ctype)) * 0.6
    else:
        score += 0.1

    # term overlap (保留，略微降权)
    scope_path = ""
    if con.scope_path:
        try:
            scope_path = " ".join([str(x) for x in con.scope_path if x])
        except Exception:
            scope_path = str(con.scope_path)

    blob = " ".join([
        _safe_lower(con.title),
        _safe_lower(con.expression),
        _safe_lower(con.value),
        _safe_lower(scope_path),
        _safe_lower(con.targets),
        _safe_lower(con.applies_to_class),
        _safe_lower(con.constrains),
        _safe_lower(con.cid),
        _safe_lower(con.norm_id),
    ])

    terms = [t.strip().lower() for t in (getattr(plan, "terms", None) or []) if t and len(t.strip()) >= 2]
    if terms:
        hit = sum(1 for t in terms[:12] if t in blob)
        score += min(1.2, 0.25 * hit)

    # context tokens overlap (保留)
    ctx_tokens = ctx.get("context_tokens") or []
    if ctx_tokens:
        try:
            ctx_text = " ".join([str(x) for x in ctx_tokens if x]).lower()
        except Exception:
            ctx_text = ""
        if ctx_text:
            c_hit = sum(1 for x in ctx_tokens[:20] if x and str(x).lower() in blob)
            score += min(1.2, 0.20 * c_hit)

    # references bonus (保留)
    if con.references:
        score += 0.2

    # ---- 新增信号 1: 类相关性 (class relevance) ----
    # 这是最关键的修复：检查约束的 applies_to_class / constrains 是否指向我们关心的类
    queried_class_tags = set(ctx.get("class_tags") or [])
    focus_tags_set = set(ctx.get("focus_tags") or [])
    all_relevant_tags = queried_class_tags | focus_tags_set

    if all_relevant_tags:
        # 构建匹配用的小写集合（xml_tag 格式 + camelCase 格式）
        relevant_lower = set()
        for t in all_relevant_tags:
            relevant_lower.add(t.lower())
            # 把 XML-TAG 转成 camelCase 用于 IRI 匹配
            camel = _xml_tag_to_camel_lower(t)
            if camel:
                relevant_lower.add(camel)

        atc = (con.applies_to_class or "").strip()
        constrains_iri = (con.constrains or "").strip()

        # A) applies_to_class 精确匹配（最强信号）
        if atc:
            if atc in all_relevant_tags or atc.upper() in {t.upper() for t in all_relevant_tags}:
                score += 3.5  # 直接命中：大幅加分
            else:
                score -= 4.0  # 明确指向别的类：重惩罚
                # 这是核心修复：NV-BLOCK-SW-COMPONENT-TYPE 等无关类的约束被压到底部

        # B) constrains IRI 模糊匹配（applies_to_class 为空时的补充信号）
        elif constrains_iri:
            constrains_lower = constrains_iri.lower()
            iri_hit = any(rt in constrains_lower for rt in relevant_lower if len(rt) >= 4)
            if iri_hit:
                score += 1.5
            else:
                # constrains 指向无关 IRI，轻度惩罚
                score -= 1.0

    # ---- 新增信号 2: targets 类名匹配 ----
    # 解析 targets JSON，看目标类名是否与查询类重叠
    if all_relevant_tags and con.targets:
        target_class_names = _extract_target_class_names(con.targets)
        if target_class_names:
            overlap = target_class_names & all_relevant_tags
            if overlap:
                score += min(2.0, 0.5 * len(overlap))

    # ---- 新增信号 3: hop_distance 惩罚 ----
    hop = getattr(con, "hop_distance", 0) or 0
    if hop > 0:
        score -= 0.8 * float(hop)  # dist=1 → -0.8, dist=2 → -1.6, dist=3 → -2.4

    return score


# 替换整个 select_constraints_for_question 函数

def select_constraints_for_question(
    kg: MetaModelConnector,
    class_tags: List[str],
    plan: QueryPlan,
    topk: Optional[int] = None,
    exclude_norm_ids: Optional[set] = None,
    context: Optional[Dict[str, Any]] = None,
) -> List[KGConstraint]:
    """
    v4: Cypher 已回退为原始版本（保证能拉到数据）。
    过滤和 hop_distance 估算全部在 Python 侧完成。
    """
    k = max(1, int(topk if topk is not None else plan.topk_norms))
    exclude_norm_ids = exclude_norm_ids or set()
    ctx = context or {}

    queried_tags_set = set(class_tags or [])
    focus_tags_set = set(ctx.get("focus_tags") or [])
    all_known_tags = queried_tags_set | focus_tags_set
    all_known_upper = {t.upper() for t in all_known_tags if t}

    all_cons: List[KGConstraint] = []
    seen: set[str] = set(exclude_norm_ids)

    for ct in (class_tags or []):
        try:
            cons = kg.get_constraints_for_class(ct, include_inherited=True)
        except Exception:
            cons = []
        for c in cons:
            if not c or not c.norm_id:
                continue
            if c.norm_id in seen:
                continue
            seen.add(c.norm_id)

            # ✅ Python 侧 applies_to_class 软过滤（降分而非直接丢弃）
            # 以及 hop_distance 估算
            atc = (c.applies_to_class or "").strip().upper()
            if atc:
                if atc in all_known_upper:
                    c.hop_distance = 0   # 精确匹配本类
                else:
                    c.hop_distance = 2   # 指向别的类 → 视为远亲
            else:
                # applies_to_class 为空：通过 constrains IRI 模糊判断
                constrains_lower = (c.constrains or "").lower()
                if any(t.lower() in constrains_lower for t in all_known_tags if len(t) >= 4):
                    c.hop_distance = 0
                else:
                    c.hop_distance = 1   # 不确定 → 中等距离

            all_cons.append(c)

    ranked = sorted(all_cons, key=lambda c: _score_constraint(c, plan, context=context), reverse=True)
    top = ranked[:k]

    # expand references closure (保留原逻辑)
    if getattr(plan, "expand_references", False) and len(top) < k:
        budget = min(int(getattr(plan, "max_reference_expansions", 0)), max(0, k - len(top)))
        extra: List[KGConstraint] = []
        for c in top:
            if budget <= 0:
                break
            for rid in (c.references or []):
                if budget <= 0:
                    break
                if not rid or rid in seen:
                    continue
                got = kg.get_constraint_by_id(rid)
                if got and got.norm_id and got.norm_id not in seen:
                    seen.add(got.norm_id)
                    extra.append(got)
                    budget -= 1
        top = top + extra

    return top[:k]

def select_and_canonicalize_norms(
        kg: MetaModelConnector,
        class_tags: List[str],
        plan: QueryPlan,
        context: Optional[Dict[str, Any]] = None,
) -> List[CanonicalNorm]:
    """
    v4 分池 NormBank:
      Pool A: meta:def（每个类 1 条，独立预算）
              - ✅ 现在 meta:def 会拼接该类在“本 ARXML 结构里出现过”的 attribute.description（若提供）
      Pool B: real constraints（独立预算 = max(topk, n_class)）
    两池不互相挤占。
    """
    base_topk = max(1, int(plan.topk_norms))
    profile = (getattr(plan, "profile", None) or "").strip().lower()
    focus_set = set(getattr(plan, "focus_tags", None) or [])

    ctx = context or {}
    # ✅ main.py 传入：kg_class_tag -> list[{xml_tag, xml_wrapper_tag, description, arxml_parent_tag}]
    meta_attr_desc: Dict[str, List[Dict[str, str]]] = ctx.get("meta_attr_desc") or {}

    n_class = len(class_tags or [])
    meta_budget = n_class
    constr_budget = max(base_topk, n_class)

    # 排序: focus classes first
    ordered: List[str] = []
    seen_cls: set[str] = set()
    for t in (class_tags or []):
        if t in focus_set and t not in seen_cls:
            ordered.append(t); seen_cls.add(t)
    for t in (class_tags or []):
        if t not in seen_cls:
            ordered.append(t); seen_cls.add(t)

    # =========================================================
    # Pool A: meta:def（类定义 + 该类在本ARXML中出现过的属性描述）
    # =========================================================
    picked_meta: List[CanonicalNorm] = []

    def _format_attr_desc_items(items: List[Dict[str, str]], max_lines: int = 20) -> str:
        """
        items: [{"xml_tag": "...", "xml_wrapper_tag": "...", "description": "...", "arxml_parent_tag": "..."}]
        """
        if not items:
            return ""
        # 去重：同一类下的 (xml_tag, wrapper, desc) 只保留一次
        seen = set()
        lines: List[str] = []
        for it in items:
            xml_tag = (it.get("xml_tag") or "").strip()
            if not xml_tag:
                continue
            wrap = (it.get("xml_wrapper_tag") or "").strip()
            desc = (it.get("description") or "").strip()
            if not desc:
                continue
            k = (xml_tag, wrap, desc)
            if k in seen:
                continue
            seen.add(k)

            prefix = f"- {xml_tag}"
            if wrap:
                prefix += f" (wrapper: {wrap})"
            lines.append(f"{prefix}: {desc}")

            if len(lines) >= max_lines:
                break

        if not lines:
            return ""
        return "Attribute descriptions (observed in ARXML):\n" + "\n".join(lines)

    def _make_meta_norm(tag: str, requirement_text: str, raw_extra: Optional[Dict[str, Any]] = None) -> CanonicalNorm:
        raw = {
            "cid": f"meta_def_{tag}",
            "constraint_type": "definition",
            "id_type": "meta_description",
            "is_active": True,
            "expression": requirement_text,
            "value": None,
            "scope_path": ["Meta-model"],
            "targets": None,
            "references": None,
            "section_iri": None,
            "applies_to_class": tag,
            "constrains": None,
        }
        if raw_extra:
            raw.update(raw_extra)
        return CanonicalNorm(
            norm_id=f"meta:def:{tag}",
            title=f"Definition of {tag}",
            severity="definition",
            scope=tag,
            condition="Meta-model class definition",
            requirement=requirement_text,
            check_hint=None,
            raw=raw,
        )

    for ct in ordered:
        if len(picked_meta) >= meta_budget:
            break

        class_desc = ""
        attrs_desc_text = ""

        try:
            class_def = kg.get_class_definition(ct)
        except Exception:
            class_def = None

        if class_def:
            class_desc = ((class_def.get("class_description") or "").strip())

        # ✅ 拼接：只拼接 main.py 通过“匹配属性”阶段收集到的 attribute.description
        attrs_desc_text = _format_attr_desc_items(meta_attr_desc.get(ct) or [], max_lines=20).strip()

        parts = []
        if class_desc:
            parts.append(class_desc)
        if attrs_desc_text:
            parts.append(attrs_desc_text)

        requirement_text = "\n\n".join(parts).strip()
        if requirement_text:
            picked_meta.append(
                _make_meta_norm(
                    ct,
                    requirement_text,
                    raw_extra={
                        "meta_attr_desc_count": len(meta_attr_desc.get(ct) or []),
                    },
                )
            )

    # =========================================================
    # Pool B: real constraints
    # =========================================================
    picked_cons: List[KGConstraint] = []
    used_norm_ids: set[str] = set()

    # B-1) Coverage-first: 每个类尝试拿 1 条 definition 约束
    for ct in ordered:
        if len(picked_cons) >= constr_budget:
            break

        ct_upper = ct.upper()
        try:
            cons_for_class = kg.get_constraints_for_class(ct, include_inherited=True)
        except Exception:
            cons_for_class = []

        defs_direct = [c for c in cons_for_class
                       if (c.constraint_type or "").strip().lower() == "definition"
                       and c.norm_id not in used_norm_ids
                       and ((c.applies_to_class or "").strip().upper() in ("", ct_upper))]

        defs_any = [c for c in cons_for_class
                    if (c.constraint_type or "").strip().lower() == "definition"
                    and c.norm_id not in used_norm_ids] if not defs_direct else []

        defs = defs_direct or defs_any

        # --- DEBUG（上线后可删） ---
        print(f"   [DEBUG-B1] class={ct} "
              f"raw={len(cons_for_class)} "
              f"defs_direct={len(defs_direct)} "
              f"defs_any={len(defs_any)} "
              f"picked={'YES' if defs else 'NO'}")

        if defs:
            best_def = max(defs, key=lambda c: _score_constraint(c, plan, context=context))
            picked_cons.append(best_def)
            used_norm_ids.add(best_def.norm_id)

    # B-2) Fill: 全局排序填满剩余预算
    remain = constr_budget - len(picked_cons)
    if remain > 0:
        fill_context = dict(context) if context else {}
        fill_context.setdefault("class_tags", list(ordered))
        fill_context.setdefault("focus_tags", list(focus_set))

        more = select_constraints_for_question(
            kg,
            class_tags=class_tags,
            plan=plan,
            topk=remain,
            exclude_norm_ids=used_norm_ids,
            context=fill_context,
        )
        for c in more:
            if c and c.norm_id and c.norm_id not in used_norm_ids:
                picked_cons.append(c)
                used_norm_ids.add(c.norm_id)

    # --- DEBUG（上线后可删） ---
    print(f"   [DEBUG-Pool] meta={len(picked_meta)} constraints={len(picked_cons)} "
          f"(budget: meta={meta_budget} constr={constr_budget})")

    # =========================================================
    # 合并 + 排序
    # =========================================================
    constraint_norms = [canonicalize(c) for c in picked_cons]

    def _sort_key(norm: CanonicalNorm):
        raw = norm.raw or {}
        id_type = (raw.get("id_type") or "other").lower()
        ctype = (raw.get("constraint_type") or "other").lower()
        active = raw.get("is_active")
        is_meta = 1 if id_type == "meta_description" else 0
        if profile == "compliance_check":
            def_rank = 1 if ctype == "definition" else 0
        else:
            def_rank = 0 if ctype == "definition" else 1
        active_rank = 0 if active is True else 1
        return (is_meta, def_rank, active_rank, norm.title or "")

    constraint_norms.sort(key=_sort_key)
    picked_meta.sort(key=_sort_key)

    return constraint_norms + picked_meta
