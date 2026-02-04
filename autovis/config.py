from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Literal
import os
import yaml


@dataclass(frozen=True)
class LLMConfig:
    model: str = "gpt-4o"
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


RunMode = Literal["extract", "audit"]
SupportMode = Literal["llm_judge", "heuristic"]


@dataclass(frozen=True)
class RunConfig:
    # 右键 main.py 直接运行所用的默认参数（全部来自 config.yaml）
    mode: RunMode = "audit"
    input_file: str = ""        # 为空则自动从 input_dir 里选
    input_glob: str = "*.arxml"
    question: str = "Check compliance: does this ARXML violate any MUST/SHALL constraints? Provide auditable evidence."
    support_mode: SupportMode = "llm_judge"
    planner_enabled: bool = True
    print_plan: bool = True
    # === 新增：Prompt Dump 开关 ===
    dump_prompts: bool = False
    dump_prompts_dir: str = ""  # 空则默认用 paths.output_json_dir/prompts
    dump_prompts_include_fallback: bool = True  # 是否把 JSON mode/fallback 的 prompt 也落盘


@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig
    neo4j: Neo4jConfig
    paths: PathConfig
    run: RunConfig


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

    run = RunConfig(
        mode=run_raw.get("mode", "audit"),
        input_file=run_raw.get("input_file", "") or "",
        input_glob=run_raw.get("input_glob", "*.arxml"),
        question=run_raw.get("question", RunConfig.question),
        support_mode=run_raw.get("support_mode", "llm_judge"),
        planner_enabled=bool(run_raw.get("planner_enabled", True)),
        print_plan=bool(run_raw.get("print_plan", True)),

        # 新增
        dump_prompts=bool(run_raw.get("dump_prompts", False)),
        dump_prompts_dir=str(run_raw.get("dump_prompts_dir", "")) or "",
        dump_prompts_include_fallback=bool(run_raw.get("dump_prompts_include_fallback", True)),
    )

    return AppConfig(llm=llm, neo4j=neo, paths=paths, run=run)
