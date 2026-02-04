import glob
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import defaultdict, Counter

from autovis.config import load_config

# 兼容不同项目布局（autovis / src）
try:
    from autovis.kg.neo4j_connector import MetaModelConnector
    from autovis.extraction.schema_builder import SchemaSynthesizer
    from autovis.extraction.llm_agent import LLMExtractor
    from autovis.visualization.puml_generator import PlantUMLGenerator

    from autovis.abox.arxml_index import ARXMLFactIndex
    from autovis.generation.claim_generator import QueryPlanner, ClaimGenerator
    from autovis.norms.canonicalize import select_and_canonicalize_norms
    from autovis.validation.validator import CitationValidator
except Exception:
    from src.kg.neo4j_connector import MetaModelConnector
    from src.extraction.schema_builder import SchemaSynthesizer
    from src.extraction.llm_agent import LLMExtractor
    from src.visualization.puml_generator import PlantUMLGenerator


def _project_root() -> Path:
    return Path(__file__).resolve().parent


def read_arxml(file_path: str) -> str:
    return Path(file_path).read_text(encoding="utf-8")


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if tag and "}" in tag else tag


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
    for t in tags:
        try:
            if kg.get_class_definition(t):
                out.append(t)
        except Exception:
            continue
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


def run_extract(target_file: str, cfg):
    print(">>> [AutoVis] Mode=extract")
    arxml_content = read_arxml(target_file)

    observed_pairs, present_tags, tag_counter = build_observed_pairs(arxml_content)
    print(f"   [ARXML] Unique tags observed: {len(present_tags)}")

    print(">>> [Step 1] Connecting to Knowledge Graph...")
    kg = MetaModelConnector()
    synthesizer = SchemaSynthesizer()

    root_type = detect_root_type(tag_counter, kg)
    print(f"   [Schema] Root type inferred: {root_type}")

    try:
        dynamic_model = synthesizer.synthesize_schema(
            root_type,
            kg,
            observed_pairs=observed_pairs,
            present_tags=present_tags
        )
    except TypeError:
        dynamic_model = synthesizer.synthesize_schema(root_type, kg)

    kg.close()

    print(f"   [Schema] Generated Pydantic Model: {dynamic_model.__name__}")
    print(f"   [Schema] Fields: {list(dynamic_model.model_fields.keys())}")

    print(">>> [Step 2] Neuro-Symbolic Extraction...")
    llm = LLMExtractor()
    result = llm.extract(arxml_content, dynamic_model)
    if not result:
        print("   [Fail] Extraction returned None.")
        return

    out_dir = Path(cfg.paths.output_puml_dir)
    if not out_dir.is_absolute():
        out_dir = (_project_root() / out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    puml_path = out_dir / f"{Path(target_file).name}.puml"
    print(">>> [Step 3] Visualizing...")
    puml_code = PlantUMLGenerator.generate(result)
    puml_path.write_text(puml_code, encoding="utf-8")

    print(f"   [Success] Visualization saved to {puml_path}")


def run_audit(target_file: str, question: str, cfg):
    print(">>> [AutoVis] Mode=audit")
    print(f"   [Input] {Path(target_file).name}")
    print(f"   [Q] {question}")

    # ABox: FactBank
    fact_index = ARXMLFactIndex.from_file(target_file)
    fact_index.build()

    tags_sorted = sorted(fact_index.by_tag.keys(), key=lambda t: len(fact_index.by_tag.get(t, [])), reverse=True)
    available_tags = tags_sorted[:120]

    # Stage-1 Planner
    if cfg.run.planner_enabled:
        planner = QueryPlanner()
        plan = planner.plan(question=question, available_tags=available_tags)
    else:
        plan = None

    if plan is None:
        from autovis.generation.models import QueryPlan
        plan = QueryPlan(profile="compliance_check", focus_tags=available_tags[:10], terms=[])
        print("[Warn] Planner disabled/failed; using fallback QueryPlan.")

    if cfg.run.print_plan:
        print(f"   [Plan] profile={plan.profile} topk_norms={plan.topk_norms} focus_tags={plan.focus_tags[:8]}")

    focus_tags = plan.focus_tags or available_tags[:8]
    facts = fact_index.find_by_tags(focus_tags, top_k_per_tag=plan.top_k_facts_per_tag)

    # TBox+K retrieval
    kg = MetaModelConnector()
    class_tags = _infer_kg_classes_from_tags(focus_tags, kg, limit=25) or _infer_kg_classes_from_tags(available_tags, kg, limit=25)
    norms = select_and_canonicalize_norms(kg, class_tags, plan)
    kg.close()

    # Stage-2 Answer
    gen = ClaimGenerator()
    answer = gen.generate(question=question, facts=facts, norms=norms, aligned_concepts=None)
    if answer is None:
        print("[Fail] ClaimGenerator returned None.")
        return

    # Validate
    norm_index = {n.norm_id: n for n in norms}
    validator = CitationValidator(support_mode=cfg.run.support_mode)
    report = validator.validate(answer=answer, fact_index=fact_index, norm_index=norm_index)

    print("\n=== Answer (short) ===")
    print(answer.answer)
    print(f"Decision: {answer.decision}")

    print("\n=== Validation ===")
    print(f"Existence precision: {report.existence_precision:.3f}")
    if report.support_precision is not None:
        print(f"Support precision: {report.support_precision:.3f}")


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
    else:
        run_extract(target_file, cfg)


if __name__ == "__main__":
    main()
