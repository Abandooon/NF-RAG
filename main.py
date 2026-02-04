import glob
import re
from typing import Dict, List, Tuple, Optional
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


# -----------------------------
# Retrieval hygiene / prioritization
# -----------------------------

# Tags that are *structural / generic* in AUTOSAR ARXML and usually not helpful for QA retrieval.
# We filter them from available_tags so the planner doesn't waste budget on them.
COMMON_TAG_STOPLIST = {
    "ADMIN-DATA",
    "SDGS",
    "SDG",
    "SD",
    "AUTOSAR",
    "AR-PACKAGES",
    "AR-PACKAGE",
    "ELEMENTS",
    # SHORT-NAME is extremely common; we exclude it from planner tags,
    # but we may add it back in a targeted way (entity-name lookup) when needed.
    "SHORT-NAME",
}

def _filter_common_tags(tags: List[str]) -> List[str]:
    return [t for t in tags if t and t not in COMMON_TAG_STOPLIST]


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


def _build_tag_priority_from_kg(tags: List[str], kg: MetaModelConnector) -> Dict[str, float]:
    """
    Build per-tag priority using KG meta-model signals:
      - class/attribute description exists -> higher
      - definition-type constraints exist -> higher
    """
    priority: Dict[str, float] = {}
    for t in tags:
        score = 0.0
        # 1) Class meta-model definition (may include class_description + attribute descriptions)
        try:
            cd = kg.get_class_definition(t)
        except Exception:
            cd = None
        if cd:
            if (cd.get("class_description") or "").strip():
                score += 4.0
            # if class has any described attributes, boost lightly
            attrs = cd.get("attributes") or []
            if any((a.get("description") or "").strip() for a in attrs):
                score += 1.0

        # 2) Attribute meta-model definition (PROVIDED-INTERFACE-TREF etc.)
        try:
            ad = kg.get_attribute_by_xml_tag(t)
        except Exception:
            ad = None
        if ad and (ad.get("description") or "").strip():
            score += 4.0

        # 3) Definition constraints
        try:
            if kg.has_definition_constraints(t, include_inherited=True):
                score += 3.0
        except Exception:
            pass

        priority[t] = score
    return priority


def _build_description_norms(kg: MetaModelConnector, class_tags: List[str], focus_tags: List[str], terms: List[str]):
    """
    Convert KG meta-model descriptions into high-priority 'definition' norms so that NormBank
    always includes authoritative definitions even when constraint coverage is sparse.
    """
    from autovis.norms.canonicalize import CanonicalNorm

    terms_lc = [x.lower() for x in (terms or []) if x]
    out = []

    def term_hit(s: str) -> bool:
        s_lc = (s or "").lower()
        return any(t in s_lc for t in terms_lc)

    for ct in class_tags:
        try:
            cd = kg.get_class_definition(ct)
        except Exception:
            cd = None
        if not cd:
            continue

        class_desc = (cd.get("class_description") or "").strip()
        class_iri = cd.get("class_iri") or ct
        if class_desc:
            out.append(CanonicalNorm(
                norm_id=f"meta:def:Class:{ct}",
                title=f"Definition (meta-model): {ct}",
                severity=None,
                scope=class_iri,
                condition=None,
                requirement=class_desc,
                check_hint="Authoritative definition from KG meta-model description.",
                raw={
                    "constraint_type": "definition",
                    "id_type": "meta_description",
                    "applies_to_class": ct,
                },
            ))

        # attribute descriptions
        for a in (cd.get("attributes") or []):
            desc = (a.get("description") or "").strip()
            if not desc:
                continue
            a_tag = a.get("xml_tag") or a.get("name") or ""
            # keep only if it's directly relevant to current focus_tags OR term matches
            if a_tag and (a_tag in focus_tags or term_hit(a_tag) or term_hit(desc)):
                a_iri = a.get("iri") or f"{class_iri}#{a_tag}"
                out.append(CanonicalNorm(
                    norm_id=f"meta:def:Attr:{ct}:{a_tag}",
                    title=f"Definition (meta-model): {ct}.{a_tag}",
                    severity=None,
                    scope=a_iri,
                    condition=None,
                    requirement=desc,
                    check_hint="Authoritative attribute definition from KG meta-model description.",
                    raw={
                        "constraint_type": "definition",
                        "id_type": "meta_description",
                        "applies_to_class": ct,
                        "constrains": a_iri,
                    },
                ))
    return out


def _prioritize_norms(norms, plan, topk: int):
    """
    Re-rank norms so that:
      1) meta-model descriptions (id_type=meta_description) first
      2) constraint_type=definition next
      3) then follow plan.constraint_type_priority / id_type_preference
    """
    # de-dup by norm_id
    uniq = {}
    for n in norms or []:
        uniq[getattr(n, "norm_id", None) or id(n)] = n
    norms = list(uniq.values())

    ct_order = {ct: i for i, ct in enumerate(plan.constraint_type_priority or [])}
    id_order = {it: i for i, it in enumerate(plan.id_type_preference or [])}

    def key(n):
        raw = getattr(n, "raw", None) or {}
        ctype = (raw.get("constraint_type") or getattr(n, "constraint_type", None) or "other").lower()
        idt = (raw.get("id_type") or getattr(n, "id_type", None) or "other")
        # 0 = highest
        meta = 0 if idt == "meta_description" else 1
        defin = 0 if ctype == "definition" else 1
        c_rank = ct_order.get(ctype, 999)
        i_rank = id_order.get(idt, 999)
        # prefer active constraints if present
        active = raw.get("is_active")
        active_rank = 0 if active is True else 1
        return (meta, defin, active_rank, c_rank, i_rank, (getattr(n, "title", "") or ""))

    norms.sort(key=key)
    return norms[: max(0, int(topk))]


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
    fact_index.build()

    print(f"   [FactBank] Total facts: {len(fact_index.by_id)}")
    print(f"   [FactBank] Unique tags: {len(fact_index.by_tag)}")

    # ✅ 显示 Top-10 标签统计
    tags_sorted = sorted(fact_index.by_tag.keys(), key=lambda t: len(fact_index.by_tag.get(t, [])), reverse=True)
    print(f"   [FactBank] Top-10 tags by count:")
    for i, tag in enumerate(tags_sorted[:10], 1):
        count = len(fact_index.by_tag.get(tag, []))
        print(f"      {i}. {tag}: {count} facts")

    # ✅ 过滤通用标签：不让 planner 把预算浪费在结构标签上
    available_tags = _filter_common_tags(tags_sorted[:120])

    # Stage-1 Planner
    print("\n>>> [Step 2] Query Planning...")
    if cfg.run.planner_enabled:
        planner = QueryPlanner()
        plan = planner.plan(question=question, available_tags=available_tags)
    else:
        plan = None

    if plan is None:
        from autovis.generation.models import QueryPlan
        plan = QueryPlan(profile="compliance_check", focus_tags=available_tags[:10], terms=[])
        print("[Warn] Planner disabled/failed; using fallback QueryPlan.")

    # ✅ 详细打印 Plan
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

    # Open KG early because we use it for fact prioritization and norm retrieval
    kg = MetaModelConnector()

    # Stage-2: Fact Retrieval
    print("\n>>> [Step 3] Retrieving Facts from FactBank...")
    # ✅ 强制 focus_tags ⊆ available_tags，并且再次过滤通用标签
    focus_tags = [t for t in (_filter_common_tags(plan.focus_tags) if plan.focus_tags else []) if t in available_tags] or available_tags[:8]

    tag_priority = _build_tag_priority_from_kg(focus_tags, kg)
    per_tag_k = {t: int(plan.top_k_facts_per_tag) for t in focus_tags}
    # Give more budget to high-priority tags (meta-model described or has definition constraints)
    for t, s in tag_priority.items():
        if s >= 6.0:
            per_tag_k[t] = min(max(per_tag_k[t], 10), 20)
        elif s >= 4.0:
            per_tag_k[t] = min(max(per_tag_k[t], 8), 20)

    facts = fact_index.find_by_tags_ranked(
        focus_tags,
        top_k_per_tag=plan.top_k_facts_per_tag,
        terms=plan.terms,
        tag_priority=tag_priority,
        per_tag_k=per_tag_k,
    )

    # Targeted add-back: entity SHORT-NAME facts (only for detected entity tokens)
    for tok in _extract_entity_tokens(question, plan.terms):
        for f in fact_index.find_by_keyword_in_tag("SHORT-NAME", tok, top_k=2):
            if all(x.fact_id != f.fact_id for x in facts):
                facts.append(f)

    print(f"   [Facts] Retrieved {len(facts)} facts from {len(focus_tags)} focus tags")
    # ✅ 显示部分事实样例
    if facts:
        print(f"   [Facts] Sample (first 3):")
        for i, f in enumerate(facts[:3], 1):
            print(f"      {i}. [{f.tag}] {f.xpath[:80]}...")
            print(f"         text: {f.text[:60]}...")
    else:
        print(f"   [Facts] ⚠️  WARNING: No facts retrieved! Check focus_tags relevance.")

    # TBox+K retrieval
    print("\n>>> [Step 4] Retrieving Norms from KG...")

    # ✅ 1) 打印实际 import 的 connector 文件路径（确认改的是同一个文件）
    import inspect
    print(f"   [KG] MetaModelConnector loaded from: {inspect.getfile(MetaModelConnector)}")

    # ✅ 2) 打印 KG 探针：Class/Attribute/Constraint 数量 + 样例
    try:
        info = kg.probe(sample_n=3)
        print(f"   [KG] cfg_database={info.get('database')}  db_name={info.get('db_name')}")
        n_con = info.get("n_con_like", info.get("n_constraint_like", info.get("n_constraint", "NA")))
        print(f"   [KG] n_class={info['n_class']}  n_attr={info['n_attr']}  n_constraint={n_con}")
        print(f"   [KG] class_samples={info['class_samples']}")
    except Exception as e:
        print(f"   [KG] probe failed: {type(e).__name__}: {e}")

    # ✅ 3) 直接验证关键 tag 是否命中
    try:
        d = kg.get_class_definition("APPLICATION-SW-COMPONENT-TYPE")
        print(f"   [KG] test get_class_definition('APPLICATION-SW-COMPONENT-TYPE') => {'HIT' if d else 'MISS'}")
        if d:
            print(
                f"       class_tag={d.get('class_tag')}  class_name={d.get('class_name')}  class_iri={d.get('class_iri')}")
    except Exception as e:
        print(f"   [KG] test lookup failed: {type(e).__name__}: {e}")

    # ✅ 推断类标签（从 focus_tags 中筛选 KG 中存在的类）
    class_tags = _infer_kg_classes_from_tags(focus_tags, kg, limit=25)
    if not class_tags:
        print(f"   [Norms] ⚠️  No valid class tags found in focus_tags, trying available_tags...")
        class_tags = _infer_kg_classes_from_tags(available_tags, kg, limit=25)

    print(f"   [Norms] Inferred {len(class_tags)} class tags from KG:")
    for i, ct in enumerate(class_tags[:5], 1):
        print(f"      {i}. {ct}")

    norms = select_and_canonicalize_norms(kg, class_tags, plan)

    # Inject high-priority meta-model descriptions as 'definition' norms
    try:
        desc_norms = _build_description_norms(kg, class_tags, focus_tags, plan.terms)
    except Exception as e:
        print(f"   [Norms] description-norm synthesis failed: {type(e).__name__}: {e}")
        desc_norms = []

    norms = _prioritize_norms((norms or []) + (desc_norms or []), plan, topk=plan.topk_norms)

    kg.close()

    print(f"   [Norms] Retrieved {len(norms)} norms after selection & canonicalization")
    # ✅ 显示部分规范样例
    if norms:
        print(f"   [Norms] Sample (first 3):")
        for i, n in enumerate(norms[:3], 1):
            print(f"      {i}. [{n.severity or 'N/A'}] {n.title[:60]}...")
            print(f"         scope: {n.scope}")
            print(f"         requirement: {(n.requirement or 'N/A')[:80]}...")
    else:
        print(f"   [Norms] ⚠️  WARNING: No norms retrieved! Check class_tags or KG constraints.")

    # ✅ 关键检查点：如果 Facts 或 Norms 为空，给出明确提示
    if not facts:
        print("\n   ⚠️  CRITICAL: FactBank is empty. Possible reasons:")
        print("      1. focus_tags don't match actual ARXML tags")
        print("      2. top_k_facts_per_tag is too small")
        print("      3. ARXML file structure differs from expectations")

    if not norms:
        print("\n   ⚠️  CRITICAL: NormBank is empty. Possible reasons:")
        print("      1. No constraints exist in KG for these class_tags")
        print("      2. Constraint selection filters are too strict")
        print("      3. KG database connection or data issue")

    # Stage-3: Answer Generation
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
