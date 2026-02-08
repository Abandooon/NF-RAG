from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Literal, List
import os
import yaml



@dataclass(frozen=True)
class LLMConfig:
    model: str = "gpt-5"
    base_url: str = "https://api.openai.com/v1"
    api_key: Optional[str] = None
    temperature: float = 0.1
    max_tokens: Optional[int] = None
    # 你 yaml 里有 context_window，这里接住（不强制使用）
    context_window: Optional[int] = None


@dataclass(frozen=True)
class Neo4jConfig:
    uri: str
    user: str
    password: str
    database: Optional[str] = None


@dataclass(frozen=True)
class PathConfig:
    input_dir: str = "data/input_arxml"
    output_json_dir: str = "data/output_json"
    output_puml_dir: str = "data/output_diagrams"


@dataclass(frozen=True)
class VectorConfig:
    model: str = "text-embedding-3-small"
    cache_enabled: bool = True
    cache_dir: str = "data/embeddings"

    # ✅ Embedding 专用配置（支持你 YAML 的 key/url/url2）
    api_key: Optional[str] = None
    base_url: Optional[str] = None


@dataclass(frozen=True)
class RetrievalConfig:
    strategy: str = "hybrid"  # baseline | hybrid
    max_inheritance_hops: int = 3
    distance_penalty_per_hop: float = 0.25
    vector: VectorConfig = field(default_factory=VectorConfig)
    weights: Dict[str, float] = field(default_factory=lambda: {
        'vector_sim': 0.4,
        'structure_dist': 0.4,
        'type_bonus': 0.2
    })
    type_priorities: Dict[str, float] = field(default_factory=lambda: {
        'Definition': 1.0,
        'Rule': 0.8,
        'Cardinality': 0.7,
        'Invariant': 0.6,
        'Existence': 0.5,
        'default': 0.3
    })



@dataclass(frozen=True)
class PlannerFallbackConfig:
    profile: str = "compliance_check"
    topk_norms: int = 20
    expand_references: bool = True
    top_k_facts_per_tag: int = 20

    # 与 QueryPlan 的枚举保持一致（models.py 里定义了默认值）:contentReference[oaicite:8]{index=8}
    id_type_preference: List[str] = field(default_factory=lambda: ["constr", "TPS_SWCT", "other"])
    constraint_type_priority: List[str] = field(
        default_factory=lambda: ["definition", "relationship", "existence", "xml_instantiation_example", "other"]
    )

    # fallback 时 focus_tags 取 available_tags 的前 N 个
    focus_tag_cap: int = 30

RunMode = Literal["extract", "audit"]
SupportMode = Literal["llm_judge", "heuristic"]
FactBankMode = Literal["full", "entity"]

@dataclass(frozen=True)
class RunConfig:
    mode: RunMode = "audit"
    input_file: str = ""
    input_glob: str = "*.arxml"
    question: str = "Check compliance: does this ARXML violate any MUST/SHALL constraints? Provide auditable evidence."
    support_mode: SupportMode = "llm_judge"
    planner_enabled: bool = True
    print_plan: bool = True

    # Prompt dump
    dump_prompts: bool = False
    dump_prompts_dir: str = ""
    dump_prompts_include_fallback: bool = True

    # ✅ 新增：FactBank 构建模式（full/entity）
    factbank_mode: FactBankMode = "entity"

    # ✅ 新增：planner 可见 tag 数量上限（替换 main.py 里写死的 120）:contentReference[oaicite:9]{index=9}
    planner_tag_cap: int = 160

    # ✅ 新增：entity slicing 配置（兼容从 run.entity 或 根级 entity 读取）:contentReference[oaicite:10]{index=10}
    entity: Dict[str, Any] = field(default_factory=dict)

    # ✅ 新增：planner 失败时的 fallback QueryPlan 参数
    fallback_plan: PlannerFallbackConfig = field(default_factory=PlannerFallbackConfig)

@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig
    neo4j: Neo4jConfig
    paths: PathConfig
    run: RunConfig
    entity: Dict[str, Any] = None
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)  # 新增



def _normalize_base_url(url: str) -> str:
    if not url:
        return "https://api.openai.com/v1"
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not url.rstrip("/").endswith("/v1") and "azure" not in url:
        url = url.rstrip("/") + "/v1"
    return url


def _project_root() -> Path:
    # autovis/config.py -> 项目根目录是 autovis 的上一级
    return Path(__file__).resolve().parent.parent


def _candidate_config_paths(config_path: Optional[str]) -> list[Path]:
    """
    支持：
      - 项目根 config.yaml（你想要的）
      - 旧的 config/config.yaml（兼容）
      - 环境变量 AUTOVIS_CONFIG / CONFIG_PATH（可选）
    """
    root = _project_root()
    cands: list[Path] = []

    env_path = os.getenv("AUTOVIS_CONFIG") or os.getenv("CONFIG_PATH")
    if env_path:
        cands.append(Path(env_path))

    if config_path:
        cands.append(Path(config_path))

    # 你希望的默认位置（优先级更高）
    cands.append(Path("config.yaml"))
    cands.append(Path("config/config.yaml"))

    # 同时尝试相对项目根目录
    for p in list(cands):
        if not p.is_absolute():
            cands.append(root / p)
            cands.append(root.parent / p)

    # 去重保序
    seen = set()
    uniq: list[Path] = []
    for p in cands:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(p)
    return uniq


# ===== replace in autovis/config.py: load_config =====
def load_config(config_path: Optional[str] = None) -> AppConfig:
    raw: Dict[str, Any] = {}

    chosen: Optional[Path] = None
    for p in _candidate_config_paths(config_path):
        if p.exists():
            chosen = p
            break

    if chosen:
        raw = yaml.safe_load(chosen.read_text(encoding="utf-8")) or {}
    else:
        raw = {}

    llm_raw = raw.get("llm", {}) or {}
    neo_raw = raw.get("neo4j", {}) or {}
    paths_raw = raw.get("paths", {}) or {}
    run_raw = raw.get("run", {}) or {}

    # ✅ 兼容两种放法：顶层 entity 或 run.entity
    entity_raw = raw.get("entity")
    if entity_raw is None:
        entity_raw = run_raw.get("entity")
    if not isinstance(entity_raw, dict):
        entity_raw = None

    api_key = os.getenv("LLM_API_KEY") or llm_raw.get("api_key")

    llm = LLMConfig(
        model=llm_raw.get("model", "gpt-4o"),
        base_url=_normalize_base_url(llm_raw.get("base_url", "https://api.openai.com/v1")),
        api_key=api_key,
        temperature=float(llm_raw.get("temperature", 0.1)),
        max_tokens=llm_raw.get("max_tokens"),
        context_window=llm_raw.get("context_window"),
    )

    neo = Neo4jConfig(
        uri=neo_raw["uri"],
        user=neo_raw["user"],
        password=neo_raw["password"],
        database=neo_raw.get("database"),
    )

    paths = PathConfig(
        input_dir=paths_raw.get("input_dir", "data/input_arxml"),
        output_json_dir=paths_raw.get("output_json_dir", "data/output_json"),
        output_puml_dir=paths_raw.get("output_puml_dir", "data/output_diagrams"),
    )

    # ✅ 兼容：entity 既可能在 run.entity，也可能像你现在这样在根级 entity :contentReference[oaicite:12]{index=12}
    entity_raw = (run_raw.get("entity") or raw.get("entity") or {}) or {}

    fb_raw = (run_raw.get("fallback_plan") or {}) or {}
    fallback_plan = PlannerFallbackConfig(
        profile=fb_raw.get("profile", PlannerFallbackConfig.profile),
        topk_norms=int(fb_raw.get("topk_norms", PlannerFallbackConfig.topk_norms)),
        expand_references=bool(fb_raw.get("expand_references", PlannerFallbackConfig.expand_references)),
        top_k_facts_per_tag=int(fb_raw.get("top_k_facts_per_tag", PlannerFallbackConfig.top_k_facts_per_tag)),
        id_type_preference=list(fb_raw.get("id_type_preference", PlannerFallbackConfig().id_type_preference)),
        constraint_type_priority=list(
            fb_raw.get("constraint_type_priority", PlannerFallbackConfig().constraint_type_priority)),
        focus_tag_cap=int(fb_raw.get("focus_tag_cap", PlannerFallbackConfig.focus_tag_cap)),
    )

    # ✅ 如果用户没显式写 factbank_mode：有 entity 配置就默认 entity，否则 full
    factbank_mode = run_raw.get("factbank_mode")
    if not factbank_mode:
        factbank_mode = "entity" if entity_raw else "full"

    run = RunConfig(
        mode=run_raw.get("mode", "audit"),
        input_file=run_raw.get("input_file", "") or "",
        input_glob=run_raw.get("input_glob", "*.arxml"),
        question=run_raw.get("question", RunConfig.question),
        support_mode=run_raw.get("support_mode", "llm_judge"),
        planner_enabled=bool(run_raw.get("planner_enabled", True)),
        print_plan=bool(run_raw.get("print_plan", True)),

        dump_prompts=bool(run_raw.get("dump_prompts", False)),
        dump_prompts_dir=str(run_raw.get("dump_prompts_dir", "")) or "",
        dump_prompts_include_fallback=bool(run_raw.get("dump_prompts_include_fallback", True)),

        factbank_mode=factbank_mode,
        planner_tag_cap=int(run_raw.get("planner_tag_cap", 160)),
        entity=entity_raw,
        fallback_plan=fallback_plan,
    )

    retrieval_raw = raw.get("retrieval", {}) or {}
    vector_raw = retrieval_raw.get("vector", {}) or {}

    # ✅ 允许 Embedding 独立 key / base_url（优先环境变量，其次 YAML）
    embedding_key = (
            os.getenv("EMBEDDING_API_KEY")
            or vector_raw.get("api_key")
            or vector_raw.get("key")
    )

    embedding_url = (
            os.getenv("EMBEDDING_BASE_URL")
            or vector_raw.get("base_url")
            or vector_raw.get("url2")  # 你配置里更“完整”的那个
            or vector_raw.get("url")
    )

    vector_cfg = VectorConfig(
        model=vector_raw.get("model", "text-embedding-3-small"),
        cache_enabled=bool(vector_raw.get("cache_enabled", True)),
        cache_dir=vector_raw.get("cache_dir", "data/embeddings"),
        api_key=embedding_key,
        base_url=_normalize_base_url(embedding_url) if embedding_url else None,
    )

    retrieval = RetrievalConfig(
        strategy=retrieval_raw.get("strategy", "baseline"),
        max_inheritance_hops=int(retrieval_raw.get("max_inheritance_hops", 3)),
        distance_penalty_per_hop=float(retrieval_raw.get("distance_penalty_per_hop", 0.25)),
        vector=vector_cfg,
        weights=retrieval_raw.get("weights", RetrievalConfig().weights),
        type_priorities=retrieval_raw.get("type_priorities", RetrievalConfig().type_priorities)
    )

    return AppConfig(
        llm=llm,
        neo4j=neo,
        paths=paths,
        run=run,
        entity=entity_raw,
        retrieval=retrieval  # 新增
    )

