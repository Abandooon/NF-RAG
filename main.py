import glob
import re
from typing import Dict, List, Tuple, Optional,Set
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import defaultdict, Counter
from autovis.config import load_config
from autovis.kg.neo4j_connector import MetaModelConnector
from autovis.extraction.schema_builder import SchemaSynthesizer
from autovis.extraction.llm_agent import LLMExtractor
from autovis.visualization.puml_generator import PlantUMLGenerator
from autovis.abox.arxml_index import ARXMLFactIndex
from autovis.generation.claim_generator import QueryPlanner, ClaimGenerator
from autovis.norms.canonicalize import select_and_canonicalize_norms
from autovis.validation.validator import CitationValidator



def _project_root() -> Path:
    return Path(__file__).resolve().parent


def read_arxml(file_path: str) -> str:
    return Path(file_path).read_text(encoding="utf-8")


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if tag and "}" in tag else tag

def _xpath_tags(xpath: str) -> List[str]:
    # /A/B/C[1]/D -> ["A","B","C","D"]
    if not xpath:
        return []
    parts = [p for p in xpath.split("/") if p]
    out = []
    for p in parts:
        p = re.sub(r"\[\d+\]$", "", p)  # 去掉 [i]
        if p:
            out.append(p)
    return out


def _build_norm_context_tokens(facts, root_type: str, class_tags: List[str], focus_tags: List[str]) -> List[str]:
    # 尽量用“可解释”的 token：来自 ARXML xpath/tag + KG 推断 class_tags + focus_tags + root_type
    toks: List[str] = []
    toks.append(root_type)
    toks.extend(class_tags or [])
    toks.extend(focus_tags or [])
    for f in (facts or []):
        toks.append(getattr(f, "tag", "") or "")
        toks.extend(_xpath_tags(getattr(f, "xpath", "") or ""))

    # 去重保序
    seen = set()
    out = []
    for x in toks:
        x = str(x or "").strip()
        if not x:
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)

    return out


def _extract_entity_tokens(question: str, terms: List[str]) -> List[str]:
    """
    Extract "entity-like" tokens (e.g., ASW_COM, MCU01, etc.) for targeted SHORT-NAME retrieval.
    This avoids letting SHORT-NAME dominate planner search while still supporting audit evidence.
    """
    text = f"{question} " + " ".join(terms or [])
    # tokens like ASW_COM, ECU1, HCU02, etc.
    toks = re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", text)
    # de-dup while preserving order
    out = []
    seen = set()
    for t in toks:
        if t not in seen:
            out.append(t)
            seen.add(t)
    return out[:5]


def _build_tag_priority_from_kg(tags: List[str], kg: MetaModelConnector, plan=None) -> Dict[str, float]:
    """
    Build per-tag priority using KG meta-model signals.

    NOTE:
    - In compliance_check, definitions are often "correct but useless noise".
      So we reduce 'definition constraints' boost to avoid priority inversion.
    """
    profile = (getattr(plan, "profile", None) or "").strip().lower() if plan else ""
    priority: Dict[str, float] = {}

    for t in tags:
        score = 0.0

        # 1) Class meta-model definition (description)
        try:
            cd = kg.get_class_definition(t)
        except Exception:
            cd = None
        if cd:
            if (cd.get("class_description") or "").strip():
                score += 4.0
            attrs = cd.get("attributes") or []
            if any((a.get("description") or "").strip() for a in attrs):
                score += 1.0

        # 2) Attribute meta-model definition
        try:
            ad = kg.get_attribute_by_xml_tag(t)
        except Exception:
            ad = None
        if ad and (ad.get("description") or "").strip():
            score += 4.0

        # 3) Definition constraints（在 compliance_check 下弱化）
        try:
            if kg.has_definition_constraints(t, include_inherited=True):
                score += (0.5 if profile == "compliance_check" else 3.0)
        except Exception:
            pass

        priority[t] = score

    return priority


def build_observed_pairs(arxml_text: str):
    root = ET.fromstring(arxml_text)

    parent_map = {}
    for parent in root.iter():
        for child in list(parent):
            parent_map[child] = parent

    observed = defaultdict(set)
    tag_counter = Counter()

    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if not tag:
            continue
        tag_counter[tag] += 1

        parent = parent_map.get(elem)
        if parent is None:
            continue

        p_tag = _strip_ns(parent.tag)
        observed[p_tag].add((tag, None))

        grand = parent_map.get(parent)
        if grand is not None:
            gp_tag = _strip_ns(grand.tag)
            observed[gp_tag].add((tag, p_tag))

    present_tags = set(tag_counter.keys())
    return observed, present_tags, tag_counter


def detect_root_type(tag_counter, kg: MetaModelConnector) -> str:
    ignore = {"AUTOSAR", "AR-PACKAGES", "AR-PACKAGE", "ELEMENTS", "AR-PACKAGE-REFS", "AR-PACKAGE-REF"}
    if "APPLICATION-SW-COMPONENT-TYPE" in tag_counter:
        return "APPLICATION-SW-COMPONENT-TYPE"

    candidates = [t for t, c in tag_counter.items() if c == 1 and t not in ignore]
    if not candidates:
        candidates = [t for t in tag_counter.keys() if t not in ignore]

    for t in candidates:
        try:
            if kg.get_class_definition(t):
                return t
        except Exception:
            continue

    return "APPLICATION-SW-COMPONENT-TYPE"

def _filter_attrs_by_observed_pairs(attrs, allowed_pairs):
    """
    allowed_pairs: observed_pairs[parent_tag] 中的 (child_tag, None) 或 (child_tag, wrapper_tag)
    KG attribute dict 里用 xml_tag / xml_wrapper_tag 对齐。
    """
    if not allowed_pairs:
        return attrs
    out = []
    for a in attrs or []:
        child = a.get("xml_tag")
        wrap = a.get("xml_wrapper_tag")
        if (child, None) in allowed_pairs or (child, wrap) in allowed_pairs:
            out.append(a)
    return out


def _infer_kg_classes_via_arxml_structure(
    root_class_tag: str,
    observed_pairs,
    kg: MetaModelConnector,
    seed_arxml_tags=None,
    max_depth: int = 4,
    limit: int = 30,
):
    """
    用 ARXML 的真实父子结构( observed_pairs )驱动 KG 递归，并在“匹配到的 attribute”处收集 attribute.description：
      - 从 root_class_tag 开始，取 KG class_definition(attributes)
      - 只保留 “ARXML 中确实出现过的 child_tag/wrapper_tag” 对应的 attributes
      - 对每个 attribute，如果 target_type_label == 'Class'，沿到 target class
      - 关键：下一层过滤用 arxml_key = 当前 attribute 的 xml_tag（而不是 target class 名）
        -> 解决 KG ClassTag(Ports) 与 ARXML 标签(PORTS)不一致的问题
      - visited 以 (kg_class_tag, arxml_key) 为单位，保留“同类不同外层标签”的不同语义上下文

    Returns:
      class_tags_ordered: List[str]  推断到的 KG 类(去重后按发现顺序)
      attr_tags: set[str]            过滤后涉及到的属性/子标签集合（可用于 debug）
      meta_attr_desc: Dict[str, List[Dict[str,str]]]
          key=kg_class_tag，value=该类在本 ARXML 结构里出现过的属性描述列表（仅保留有 description 的属性）
          每项示例: {"xml_tag": "...", "xml_wrapper_tag": "...", "description": "...", "arxml_parent_tag": "..."}
    """
    from collections import deque, defaultdict

    # 解析 root：保证 root_class_tag 是可命中的 KG 类
    root_def = None
    try:
        root_def = kg.get_class_definition(root_class_tag)
    except Exception:
        root_def = None
    root_kg_tag = (root_def or {}).get("class_tag") or root_class_tag

    q = deque()
    visited = set()
    class_tags_ordered = []
    class_tags_set = set()
    attr_tags = set()

    # ✅ NEW: 收集 attribute.description（只收集经过 ARXML 结构过滤后的 attrs）
    meta_attr_desc = defaultdict(list)  # kg_class_tag -> list[dict]
    _seen_attr_desc = set()  # (kg_tag, xml_tag, wrapper, desc)

    def _push(kg_tag: str, arxml_key: str, depth: int):
        st = (kg_tag, arxml_key)
        if st in visited:
            return
        visited.add(st)
        q.append((kg_tag, arxml_key, depth))
        if kg_tag not in class_tags_set:
            class_tags_set.add(kg_tag)
            class_tags_ordered.append(kg_tag)

    # seed：root 一定进队列（过滤 key 用 root 的 ARXML 标签：通常同名）
    _push(root_kg_tag, root_class_tag, 0)

    # 额外 seed：把 planner 的 focus_tags 也作为“ARXML 上下文 key”补进来
    for t in (seed_arxml_tags or []):
        try:
            d = kg.get_class_definition(t)
        except Exception:
            d = None
        if not d:
            continue
        kg_tag = d.get("class_tag") or t
        # 注意：arxml_key 用原始 tag t（保持上下文），不要用 camel 的 class_tag
        _push(kg_tag, t, 0)

    while q and len(class_tags_ordered) < limit:
        kg_tag, arxml_key, depth = q.popleft()
        if depth >= max_depth:
            continue

        try:
            class_def = kg.get_class_definition(kg_tag)
        except Exception:
            class_def = None
        if not class_def:
            continue

        attrs = class_def.get("attributes") or []
        allowed = observed_pairs.get(arxml_key, set()) if observed_pairs else set()
        attrs = _filter_attrs_by_observed_pairs(attrs, allowed)

        for a in attrs:
            child_tag = a.get("xml_tag")
            wrap_tag = a.get("xml_wrapper_tag")
            if child_tag:
                attr_tags.add(child_tag)

            # ✅ NEW: 在“匹配到的 attribute”处收集 description（只收集有 description 的属性）
            desc = (a.get("description") or "").strip()
            if desc and child_tag:
                key = (kg_tag, child_tag, wrap_tag or "", desc)
                if key not in _seen_attr_desc:
                    _seen_attr_desc.add(key)
                    meta_attr_desc[kg_tag].append(
                        {
                            "xml_tag": child_tag,
                            "xml_wrapper_tag": wrap_tag or "",
                            "description": desc,
                            "arxml_parent_tag": arxml_key,
                        }
                    )

            # 只沿“指向 Class 的属性”向下走（Primitive/Enum 不递归）
            if (a.get("target_type_label") or "") != "Class":
                continue

            tgt_ident = a.get("target_xml_tag") or a.get("target_name")
            if not tgt_ident:
                continue

            try:
                tgt_def = kg.get_class_definition(tgt_ident)
            except Exception:
                tgt_def = None
            if not tgt_def:
                continue

            tgt_kg_tag = tgt_def.get("class_tag") or tgt_ident

            # 下一层过滤 key：用 ARXML 子标签名，而不是 KG 类名
            next_arxml_key = child_tag or tgt_kg_tag
            _push(tgt_kg_tag, next_arxml_key, depth + 1)

    return class_tags_ordered, attr_tags, dict(meta_attr_desc)




def _infer_kg_classes_from_tags(tags, kg: MetaModelConnector, limit: int = 30):
    out = []
    seen = set()

    for t in tags:
        # 1) 直接按 xml_tag / name 尝试
        try:
            d = kg.get_class_definition(t)
            if d:
                ct = d.get("class_tag") or d.get("class_name")
                if ct and ct not in seen:
                    out.append(ct)
                    seen.add(ct)
        except Exception as e:
            print(f"   [KG][infer] get_class_definition('{t}') failed: {type(e).__name__}: {e}")

        if len(out) >= limit:
            break

    # 2) 兜底：用 search_classes 再反查 definition
    if not out:
        for t in tags:
            try:
                cands = kg.search_classes(t, limit=5)
            except Exception as e:
                print(f"   [KG][infer] search_classes('{t}') failed: {type(e).__name__}: {e}")
                continue

            for c in cands:
                try:
                    d = kg.get_class_definition(c.xml_tag or c.name or "")
                    if not d:
                        continue
                    ct = d.get("class_tag") or d.get("class_name")
                    if ct and ct not in seen:
                        out.append(ct)
                        seen.add(ct)
                except Exception as e:
                    print(f"   [KG][infer] fallback def failed: {type(e).__name__}: {e}")
                if len(out) >= limit:
                    break
            if len(out) >= limit:
                break

    return out

GENERIC_TAGS = {
    "ADMIN-DATA", "SDGS", "SDG", "SD",
    "AUTOSAR", "AR-PACKAGES", "AR-PACKAGE", "ELEMENTS",
    "SHORT-NAME",
}

def _filter_generic_tags(tags: list[str]) -> list[str]:
    return [t for t in tags if t not in GENERIC_TAGS]


def _infer_kg_classes_structure_driven(
    root_type: str,
    focus_tags: List[str],
    observed_pairs: Dict[str, Set[Tuple[str, Optional[str]]]],
    kg: MetaModelConnector,
    max_depth: int = 4,
    limit: int = 12,
) -> Tuple[List[str], Dict[str, List[Dict[str, str]]]]:
    """
    Structure-driven KG class inference + attribute.description collection.

    Returns:
      merged_class_tags: List[str]
      meta_attr_desc: Dict[str, List[Dict[str,str]]]
        key=kg_class_tag，value=该类在本 ARXML 结构里“真实出现过”的属性描述列表
        （来自 _infer_kg_classes_via_arxml_structure 的“匹配属性”阶段）
    """
    focus_tags = [t for t in (focus_tags or []) if t]
    focus_set = set(focus_tags)

    class_tags_ordered, _attr_tags, meta_attr_desc = _infer_kg_classes_via_arxml_structure(
        root_class_tag=root_type,
        observed_pairs=observed_pairs,
        kg=kg,
        seed_arxml_tags=focus_tags,
        max_depth=max_depth,
        limit=max(8, int(limit)),
    )

    # Force coverage: focus_tags may include attribute-ish tags; map them back to parent class
    extra: List[str] = []
    for t in focus_tags:
        try:
            cd = kg.get_class_definition(t)
        except Exception:
            cd = None
        if cd and cd.get("class_tag"):
            extra.append(cd["class_tag"])
            continue

        try:
            ad = kg.get_attribute_by_xml_tag(t)
        except Exception:
            ad = None
        if ad and ad.get("parentClass"):
            try:
                pcd = kg.get_class_definition(ad["parentClass"])
            except Exception:
                pcd = None
            if pcd and pcd.get("class_tag"):
                extra.append(pcd["class_tag"])

    # Merge + de-dup, preserve order
    merged = []
    seen = set()
    for t in (class_tags_ordered + extra):
        if not t or t in seen:
            continue
        seen.add(t)
        merged.append(t)

    # If we somehow still missed focus-set classes, append them last
    for t in focus_tags:
        if t not in seen:
            try:
                cd = kg.get_class_definition(t)
            except Exception:
                cd = None
            if cd and cd.get("class_tag") and cd["class_tag"] not in seen:
                seen.add(cd["class_tag"])
                merged.append(cd["class_tag"])

    return merged[: max(1, int(limit))], meta_attr_desc



def _resolve_input_file(cfg) -> str:
    root = _project_root()

    input_dir = Path(cfg.paths.input_dir)
    if not input_dir.is_absolute():
        input_dir = (root / input_dir).resolve()

    # 1) 优先使用 config.yaml 中指定的 input_file
    if cfg.run.input_file:
        p = Path(cfg.run.input_file)
        if not p.is_absolute():
            p = (root / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Configured input_file not found: {p}")
        return str(p)

    # 2) 否则用 input_glob 在 input_dir 中找第一个
    files = sorted(glob.glob(str(input_dir / cfg.run.input_glob)))
    if not files:
        raise FileNotFoundError(f"No ARXML files found under {input_dir} with glob {cfg.run.input_glob}")
    return files[0]


def run_audit(target_file: str, question: str, cfg):
    print(">>> [AutoVis] Mode=audit")
    print(f"   [Input] {Path(target_file).name}")
    print(f"   [Q] {question}")

    # ABox: FactBank
    print("\n>>> [Step 1] Building FactBank from ARXML...")
    fact_index = ARXMLFactIndex.from_file(target_file)

    # ✅ 新增：由 config 控制 full/entity
    fb_mode = getattr(cfg.run, "factbank_mode", "full")
    entity_cfg = getattr(cfg.run, "entity", {}) or {}
    fact_index.build(mode=fb_mode, entity_cfg=entity_cfg)

    print(f"   [FactBank] Total facts: {len(fact_index.by_id)}")
    print(f"   [FactBank] Unique tags: {len(fact_index.by_tag)}")

    tags_sorted = sorted(
        fact_index.by_tag.keys(),
        key=lambda t: len(fact_index.by_tag.get(t, [])),
        reverse=True
    )
    print(f"   [FactBank] Top-10 tags by count:")
    for i, tag in enumerate(tags_sorted[:10], 1):
        count = len(fact_index.by_tag.get(tag, []))
        print(f"      {i}. {tag}: {count} facts")

    # ✅ 过滤通用标签
    tags_for_planner = _filter_generic_tags(tags_sorted)

    # ✅ planner tag cap 由 config 控制
    tag_cap = int(getattr(cfg.run, "planner_tag_cap", 160))
    available_tags = tags_for_planner[:tag_cap]

    # Stage-1 Planner
    print("\n>>> [Step 2] Query Planning...")
    if cfg.run.planner_enabled:
        planner = QueryPlanner()
        plan = planner.plan(question=question, available_tags=available_tags)
    else:
        plan = None

    if plan is None:
        from autovis.generation.models import QueryPlan
        fb = getattr(cfg.run, "fallback_plan", None)

        if fb is None:
            plan = QueryPlan(profile="compliance_check", focus_tags=available_tags[:10], terms=[])
        else:
            plan = QueryPlan(
                profile=fb.profile,
                topk_norms=fb.topk_norms,
                expand_references=fb.expand_references,
                top_k_facts_per_tag=fb.top_k_facts_per_tag,
                focus_tags=available_tags[: max(1, fb.focus_tag_cap)],
                terms=[],
                id_type_preference=fb.id_type_preference,
                constraint_type_priority=fb.constraint_type_priority,
            )

        print("[Warn] Planner disabled/failed; using fallback QueryPlan.")

    if cfg.run.print_plan:
        print(f"   [Plan] Full Details:")
        print(f"      - profile: {plan.profile}")
        print(f"      - topk_norms: {plan.topk_norms}")
        print(f"      - expand_references: {plan.expand_references}")
        print(f"      - top_k_facts_per_tag: {plan.top_k_facts_per_tag}")
        print(f"      - focus_tags ({len(plan.focus_tags)}): {plan.focus_tags[:8]}...")
        print(f"      - terms: {plan.terms}")
        print(f"      - id_type_preference: {plan.id_type_preference}")
        print(f"      - constraint_type_priority: {plan.constraint_type_priority[:5]}...")

    focus_tags = list(plan.focus_tags or [])[:20]

    # ---------- Step 3: Retrieve Facts ----------
    print("\n>>> [Step 3] Retrieving Facts from FactBank...")
    kg = MetaModelConnector()
    tag_priority = _build_tag_priority_from_kg(focus_tags, kg, plan=plan)

    facts = fact_index.find_by_tags_ranked(
        tags=focus_tags,
        top_k_per_tag=plan.top_k_facts_per_tag,
        terms=plan.terms,
        tag_priority=tag_priority,
    )

    before_n = len(facts)
    facts = _dedupe_parent_child_facts(
        facts,
        keep_context_parent_tags={"APPLICATION-SW-COMPONENT-TYPE", "SWC-INTERNAL-BEHAVIOR", "RUNNABLE-ENTITY"},
        compact_parent_chars=900,
    )
    after_n = len(facts)

    print(f"   [Facts] Retrieved {before_n} facts from {len(focus_tags)} focus tags")
    print(f"   [Facts] Parent/child de-dup: {before_n} -> {after_n}")

    if facts:
        print(f"   [Facts] Sample (first 3):")
        for i, f in enumerate(facts[:3], 1):
            print(f"      {i}. [{f.tag}] {f.xpath}...")
            print(f"         text: {str(f.text)[:80]}...")

    # ---------- Step 4: Retrieve Norms ----------
    print("\n>>> [Step 4] Retrieving Norms from KG...")

    arxml_text = read_arxml(target_file)
    observed_pairs, present_tags, tag_counter = build_observed_pairs(arxml_text)
    root_type = detect_root_type(tag_counter, kg)
    print(f"   [Schema] Root type inferred: {root_type}")

    # ✅ CHANGED: 现在返回 (class_tags, meta_attr_desc)
    class_tags, meta_attr_desc = _infer_kg_classes_structure_driven(
        root_type=root_type,
        observed_pairs=observed_pairs,
        focus_tags=focus_tags,
        kg=kg,
        max_depth=6,
        limit=25
    )

    if not class_tags:
        # structure-driven 没推断出类：fallback 时没有“结构匹配属性”的上下文，因此 meta_attr_desc 置空
        meta_attr_desc = {}
        print(f"   [Norms] ⚠️  Structure-driven inference empty, fallback to tag->class lookup.")
        class_tags = _infer_kg_classes_from_tags(focus_tags, kg, limit=25)
        if not class_tags:
            class_tags = _infer_kg_classes_from_tags(available_tags, kg, limit=25)

    print(f"   [Norms] Inferred {len(class_tags)} class tags from KG (structure-driven):")
    for i, ct in enumerate(class_tags[:7], 1):
        print(f"      {i}. {ct}")

    context_tokens = _build_norm_context_tokens(
        facts, root_type=root_type, class_tags=class_tags, focus_tags=focus_tags
    )

    norm_context = {
        "context_tokens": context_tokens,
        "class_tags": class_tags,
        "focus_tags": focus_tags,
        "root_type": root_type,
        # ✅ NEW: Pool A(meta:def) 拼接 attribute.description
        "meta_attr_desc": meta_attr_desc,
    }
    # 转换 config 为字典格式（因为 canonicalize.py 期望 dict）
    config_dict = {
        'retrieval': {
            'strategy': cfg.retrieval.strategy,
            'max_inheritance_hops': cfg.retrieval.max_inheritance_hops,
            'distance_penalty_per_hop': cfg.retrieval.distance_penalty_per_hop,
            'vector': {
                'model': cfg.retrieval.vector.model,
                'cache_enabled': cfg.retrieval.vector.cache_enabled,
                'cache_dir': cfg.retrieval.vector.cache_dir,

                # ✅ 新增：embedding 专用 key/base_url
                'api_key': cfg.retrieval.vector.api_key,
                'base_url': cfg.retrieval.vector.base_url,
            },
            'weights': cfg.retrieval.weights,
            'type_priorities': cfg.retrieval.type_priorities
        },
        'llm': {
            'api_key': cfg.llm.api_key,
            # ✅ 新增：别再丢 base_url（canonicalize 也可能 fallback 用）
            'base_url': cfg.llm.base_url,
        },
        'paths': {
            'output_json_dir': cfg.paths.output_json_dir
        },
        'run': {
            'dump_prompts': cfg.run.dump_prompts
        }
    }

    norms = select_and_canonicalize_norms(
        kg_connector=kg,
        class_tags=class_tags,
        query_plan=plan,
        query=question,
        config=config_dict,
        norm_context=norm_context  # ✅ 修复：传入上下文（含 meta_attr_desc / focus_tags）
    )

    kg.close()

    n_meta = sum(1 for n in norms if (n.raw or {}).get("id_type") == "meta_description")
    n_real = len(norms) - n_meta
    print(f"   [Norms] Retrieved {len(norms)} norms ({n_real} constraints + {n_meta} meta:def)")
    if norms:
        print(f"   [Norms] Sample (first 3):")
        for i, n in enumerate(norms[:3], 1):
            print(f"      {i}. [{n.severity}] {n.title}...")
            print(f"         scope: {n.scope}")
            print(f"         requirement: {str(n.requirement)[:80]}...")

    # ---------- Step 5: Generate ----------
    print("\n>>> [Step 5] Generating Answer with Dual-Citation...")
    gen = ClaimGenerator()
    answer = gen.generate(question=question, facts=facts, norms=norms, aligned_concepts=None)

    if answer is None:
        print("[Fail] ClaimGenerator returned None.")
        return

    print(f"   [Answer] Generated {len(answer.claims)} claims")

    print("\n" + "=" * 60)
    print("=== Answer (short) ===")
    print(answer.answer)
    print(f"Decision: {answer.decision}")

    print("\n=== Claims ===")
    for i, c in enumerate(answer.claims, 1):
        print(f"{i}. [{c.kind}] {c.text}")
        print(f"   fact_refs: {c.fact_refs}")
        print(f"   norm_refs: {c.norm_refs}")
    print("=" * 60)


def _dedupe_parent_child_facts(
    facts: List,
    keep_context_parent_tags: Optional[Set[str]] = None,
    compact_parent_chars: int = 900,
) -> List:
    """
    Parent/child de-redundancy based on XPath ancestry.

    Policy (deterministic):
      - If a fact's xpath is an ancestor prefix of any other selected fact xpath (i.e., parent),
        then:
          * drop it by default (to remove duplication),
          * BUT for some important "context parents" (e.g., RUNNABLE-ENTITY), keep it as a
            compact header instead of full XML, to preserve context without duplicating children.

    Args:
      facts: selected facts list (in retrieval order).
      keep_context_parent_tags: tags whose parent facts are kept as compact context (default set below).
      compact_parent_chars: how many chars of parent XML to keep (<=0 means keep full parent text).
    """
    if not facts:
        return facts

    # Default: keep key entity parents as compact context (you can tune this set)
    if keep_context_parent_tags is None:
        keep_context_parent_tags = {
            "APPLICATION-SW-COMPONENT-TYPE",
            "SWC-INTERNAL-BEHAVIOR",
            "RUNNABLE-ENTITY",
        }

    # 1) de-dup by fact_id first (stable)
    uniq: List = []
    seen_ids: Set[str] = set()
    for f in facts:
        fid = getattr(f, "fact_id", None) or str(id(f))
        if fid in seen_ids:
            continue
        seen_ids.add(fid)
        uniq.append(f)
    facts = uniq

    # 2) collect xpaths (normalize trailing slash)
    xps = []
    for i, f in enumerate(facts):
        xp = (getattr(f, "xpath", "") or "").rstrip("/")
        xps.append((xp, i))

    # 3) mark parents: xp is parent if any other startswith(xp + "/")
    is_parent = [False] * len(facts)
    for i, (xp_i, _) in enumerate(xps):
        if not xp_i:
            continue
        prefix = xp_i + "/"
        for j, (xp_j, _) in enumerate(xps):
            if i == j or not xp_j:
                continue
            if xp_j.startswith(prefix):
                is_parent[i] = True
                break

    # 4) compact helper for kept parent-context facts
    def _extract_short_name(xml_text: str) -> Optional[str]:
        if not xml_text:
            return None
        m = re.search(r"<SHORT-NAME>\s*(.*?)\s*</SHORT-NAME>", xml_text, flags=re.DOTALL)
        if not m:
            return None
        sn = (m.group(1) or "").strip()
        return sn or None

    def _compact_parent_fact(fact_obj) -> None:
        if compact_parent_chars is not None and int(compact_parent_chars) <= 0:
            return  # keep full

        xml_text = (getattr(fact_obj, "xml", None) or getattr(fact_obj, "text", None) or "")
        sn = _extract_short_name(xml_text)

        header = f"[PARENT-CONTEXT] tag={getattr(fact_obj, 'tag', '')} xpath={getattr(fact_obj, 'xpath', '')}"
        if sn:
            header += f" SHORT-NAME={sn}"
        header += "\n(children omitted; see child facts for details)\n"

        body = xml_text
        limit = int(compact_parent_chars) if compact_parent_chars is not None else 0
        if limit > 0 and len(body) > limit:
            body = body[:limit] + "..."

        new_text = header + body
        # mutate in-place (Fact dataclass is mutable in your code)
        try:
            fact_obj.text = new_text
        except Exception:
            pass
        try:
            fact_obj.xml = new_text
        except Exception:
            pass

    # 5) build output (stable original order)
    out: List = []
    for idx, f in enumerate(facts):
        if is_parent[idx]:
            tag = (getattr(f, "tag", "") or "").strip()
            if tag in keep_context_parent_tags:
                _compact_parent_fact(f)
                out.append(f)
            else:
                # drop redundant ancestor
                continue
        else:
            out.append(f)

    return out



def main():
    # ✅ 右键运行 main.py：全部从 config.yaml 读取
    cfg = load_config()

    try:
        target_file = _resolve_input_file(cfg)
    except Exception as e:
        print(f"[Config Error] {e}")
        return

    if cfg.run.mode == "audit":
        run_audit(target_file, cfg.run.question, cfg)


if __name__ == "__main__":
    main()