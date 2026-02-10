from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import re

from autovis.kg.neo4j_connector import KGConstraint, MetaModelConnector
from autovis.generation.models import QueryPlan
import hashlib
import json
from pathlib import Path
from typing import List, Tuple, Dict, Any, Optional
import numpy as np

# 尝试导入 OpenAI（仅在 hybrid 模式需要）
try:
    from openai import OpenAI

    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False


class EmbeddingCache:
    """
    基于文件系统的 Embedding 缓存
    Key: sha256(text) -> Value: embedding vector (JSON)
    """

    def __init__(self, cache_dir: str):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _get_key(self, text: str) -> str:
        """生成缓存键"""
        return hashlib.sha256(text.encode('utf-8')).hexdigest()

    def get(self, text: str) -> Optional[List[float]]:
        """从缓存读取"""
        key = self._get_key(text)
        cache_file = self.cache_dir / f"{key}.json"

        if cache_file.exists():
            try:
                with open(cache_file, 'r') as f:
                    return json.load(f)
            except Exception:
                return None
        return None

    def set(self, text: str, embedding: List[float]) -> None:
        """写入缓存"""
        key = self._get_key(text)
        cache_file = self.cache_dir / f"{key}.json"

        try:
            with open(cache_file, 'w') as f:
                json.dump(embedding, f)
        except Exception:
            pass  # 缓存失败不影响主流程


class OpenAIEmbedder:
    """
    OpenAI Embedding 封装（带缓存）
    """

    def __init__(
            self,
            api_key: str,
            model: str,
            base_url: Optional[str] = None,  # ✅ 新增
            cache_dir: Optional[str] = None
    ):
        if not OPENAI_AVAILABLE:
            raise ImportError("OpenAI library not installed. Run: pip install openai")

        # ✅ 支持自定义 base_url（如代理）
        if base_url:
            base_url = self._normalize_base_url(base_url)  # ← 添加这一行
            self.client = OpenAI(api_key=api_key, base_url=base_url)
        else:
            self.client = OpenAI(api_key=api_key)

        self.model = model
        self.cache = EmbeddingCache(cache_dir) if cache_dir else None


    def _normalize_base_url(self, url: str) -> str:
        """规范化 Base URL，确保以 /v1 结尾（如果是 OpenAI 兼容接口）"""
        if not url:
            return "https://api.openai.com/v1"
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if not url.rstrip("/").endswith("/v1") and "azure" not in url:
            url = url.rstrip("/") + "/v1"
        return url

    def embed(self, text: str) -> List[float]:
        """
        获取单个文本的 embedding（优先从缓存读取）
        """
        # 尝试缓存
        if self.cache:
            cached = self.cache.get(text)
            if cached is not None:
                return cached

        # 根据模型推断维度（用于失败降级时返回零向量，避免 1536/3072 混维）
        m = (self.model or "").lower()
        if "embedding-3" in m and "large" in m:
            dim = 3072
        else:
            dim = 1536  # small / ada-002 等

        # 调用 API
        try:
            response = self.client.embeddings.create(
                input=[text],
                model=self.model
            )
            embedding = response.data[0].embedding

            # 写入缓存
            if self.cache:
                self.cache.set(text, embedding)

            return embedding
        except Exception as e:
            # API 调用失败，返回零向量（降级处理）
            print(f"[Warning] Embedding API failed: {e}")
            return [0.0] * dim

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """
        批量获取 embedding（支持缓存）
        """
        # 根据模型推断维度（用于失败降级）
        m = (self.model or "").lower()
        if "embedding-3" in m and "large" in m:
            dim = 3072
        else:
            dim = 1536

        embeddings = []
        uncached_texts = []
        uncached_indices = []

        # 第一遍：检查缓存
        for i, text in enumerate(texts):
            if self.cache:
                cached = self.cache.get(text)
                if cached is not None:
                    embeddings.append(cached)
                    continue

            # 未命中缓存
            embeddings.append(None)  # 占位
            uncached_texts.append(text)
            uncached_indices.append(i)

        # 第二遍：批量请求未缓存的
        if uncached_texts:
            try:
                response = self.client.embeddings.create(
                    input=uncached_texts,
                    model=self.model
                )
                batch_embs = [d.embedding for d in response.data]

                # 写回 embeddings + 缓存
                for idx, emb, text in zip(uncached_indices, batch_embs, uncached_texts):
                    embeddings[idx] = emb
                    if self.cache:
                        self.cache.set(text, emb)

            except Exception as e:
                print(f"[Warning] Batch embedding failed: {e}")
                # 失败则填充零向量（维度跟随模型）
                for idx in uncached_indices:
                    embeddings[idx] = [0.0] * dim

        return embeddings


def cosine_similarity_manual(vec1: List[float], vec2: List[float]) -> float:
    """
    手动计算余弦相似度（避免依赖 sklearn）
    """
    dot_product = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = sum(a * a for a in vec1) ** 0.5
    norm2 = sum(b * b for b in vec2) ** 0.5

    if norm1 == 0 or norm2 == 0:
        return 0.0

    return dot_product / (norm1 * norm2)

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
    # 新增：混合检索的元信息（仅 hybrid 模式有值）
    metadata: Optional[Dict[str, Any]] = None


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


def _hybrid_class_relevance_score(
        constraint_dict: Dict[str, Any],
        class_tags_upper: set,
) -> float:
    """
    Hybrid 专用：基于 applies_to_class / targets_json 判断约束与查询类的相关性。
    返回加分/减分值（叠加到 final_score 上）。
    """
    bonus = 0.0
    atc = (constraint_dict.get('applies_to_class') or "").strip().upper()

    if atc:
        if atc in class_tags_upper:
            bonus += 0.15          # 精确命中当前查询类
        else:
            bonus -= 0.30          # 明确指向无关类（核心过滤：NvBlock 等）
    # else: applies_to_class 为空 → 不惩罚（通用约束）

    # targets_json 辅助信号
    targets_json = constraint_dict.get('targets_json')
    if targets_json and class_tags_upper:
        target_names = _extract_target_class_names(targets_json)
        if target_names:
            target_upper = {n.upper() for n in target_names}
            overlap = target_upper & class_tags_upper
            if overlap:
                bonus += min(0.10, 0.03 * len(overlap))
            elif target_names:
                # targets 指向的全是无关类 → 轻度惩罚
                bonus -= 0.08

    return bonus


def _build_meta_def_norms(
        norm_context: Optional[Dict[str, Any]],
        kg_connector,
        class_tags: List[str],
) -> List[CanonicalNorm]:
    """
    从 norm_context.meta_attr_desc + KG class.description 构造 meta:def 类型的 CanonicalNorm。
    这些 norm 为 LLM 提供"什么是 X"的语义上下文，不代表合规约束。
    """
    meta_norms: List[CanonicalNorm] = []
    seen = set()

    # --- Pool A: attribute.description（来自 _infer_kg_classes_via_arxml_structure 阶段） ---
    meta_attr_desc = (norm_context or {}).get("meta_attr_desc") or {}
    for kg_tag, descs in meta_attr_desc.items():
        for d in descs:
            xml_tag = d.get("xml_tag") or ""
            desc = (d.get("description") or "").strip()
            if not desc:
                continue
            nid = f"meta:def:{kg_tag}/{xml_tag}"
            if nid in seen:
                continue
            seen.add(nid)
            meta_norms.append(CanonicalNorm(
                norm_id=nid,
                title=f"{kg_tag}.{xml_tag} definition",
                severity=None,
                scope=kg_tag,
                condition=None,
                requirement=desc,
                check_hint=None,
                raw={
                    "id_type": "meta_description",
                    "constraint_type": "definition",
                    "xml_tag": xml_tag,
                    "kg_class": kg_tag,
                },
            ))

    # --- Pool B: class.description（直接从 KG 查询） ---
    for tag in (class_tags or []):
        try:
            cd = kg_connector.get_class_definition(tag)
        except Exception:
            cd = None
        if not cd:
            continue
        cls_desc = (cd.get("class_description") or "").strip()
        cls_tag = cd.get("class_tag") or tag
        if not cls_desc:
            continue
        nid = f"meta:def:{cls_tag}"
        if nid in seen:
            continue
        seen.add(nid)
        meta_norms.append(CanonicalNorm(
            norm_id=nid,
            title=f"{cls_tag} meta-model definition",
            severity=None,
            scope=cls_tag,
            condition=None,
            requirement=cls_desc,
            check_hint=None,
            raw={
                "id_type": "meta_description",
                "constraint_type": "definition",
                "kg_class": cls_tag,
            },
        ))

    return meta_norms


def select_and_canonicalize_norms(
        kg_connector,
        class_tags: List[str],
        query_plan,  # 保留原有参数
        query: Optional[str] = None,  # 用户问题
        config: Optional[dict] = None,  # 配置字典
        norm_context: Optional[Dict[str, Any]] = None  # ✅ 新增：来自 main.py 的上下文
) -> List[CanonicalNorm]:
    """
    选择并规范化约束

    Args:
        kg_connector: Neo4j 连接器
        class_tags: 类标签列表
        query_plan: 查询计划对象（保留向后兼容）
        query: 用户问题（hybrid 模式必需）
        config: 配置字典（包含 retrieval 配置）
        norm_context: 上下文信息，含 meta_attr_desc / focus_tags 等

    Returns:
        规范化后的约束列表（已排序）
    """
    if not class_tags:
        return []

    # 读取配置（默认 baseline）
    retrieval_config = config.get('retrieval', {}) if config else {}
    strategy = retrieval_config.get('strategy', 'baseline')

    top_k = getattr(query_plan, 'topk_norms', 10)

    # ========== Baseline 模式（原有逻辑） ==========
    if strategy == 'baseline':
        # 收集所有 class 的约束
        all_raw_constraints = []
        for tag in class_tags:
            try:
                constraints = kg_connector.get_constraints_for_class(
                    tag,  # 单个 tag
                    include_inherited=True
                )
                all_raw_constraints.extend(constraints)
            except Exception as e:
                print(f"[Warning] Failed to get constraints for {tag}: {e}")
                continue

        # 去重（按 norm_id）
        seen_ids = set()
        unique_constraints = []
        for c in all_raw_constraints:
            if c.norm_id not in seen_ids:
                seen_ids.add(c.norm_id)
                unique_constraints.append(c)

        # 规范化
        norms = [canonicalize(c) for c in unique_constraints]

        # 原有的优先级排序（基于 raw.constraint_type）
        type_order = {'definition': 0, 'rule': 1, 'cardinality': 2}
        norms.sort(key=lambda n: type_order.get(
            (n.raw.get('constraint_type') or '').lower(),
            99
        ))

        return norms[:top_k]

    # ========== Hybrid 模式（修复版） ==========
    elif strategy == 'hybrid':
        if not query:
            # 降级到 baseline
            print("[Warning] Hybrid mode requires 'query', falling back to baseline")
            return select_and_canonicalize_norms(
                kg_connector, class_tags, query_plan, query=None, config=None
            )

        # ---- 预计算：查询类集合（用于类相关性评分） ----
        focus_tags = (norm_context or {}).get("focus_tags") or []
        all_relevant_tags = set(class_tags) | set(focus_tags)
        class_tags_upper = {t.upper() for t in all_relevant_tags if t}

        # 1. 结构化检索（带距离 + 完整字段）
        max_hops = retrieval_config.get('max_inheritance_hops', 3)
        constraints_with_dist = kg_connector.get_constraints_with_distance(
            class_tags=class_tags,
            max_hops=max_hops
        )

        if not constraints_with_dist:
            print("[Warning] Hybrid: no constraints from KG, returning meta:def only")
            meta_norms = _build_meta_def_norms(norm_context, kg_connector, class_tags)
            return meta_norms[:top_k]

        # 2. 初始化 Embedder
        vector_config = retrieval_config.get('vector', {})
        cache_enabled = vector_config.get('cache_enabled', True)
        cache_dir = vector_config.get('cache_dir', 'data/embeddings') if cache_enabled else None

        import os

        def _pick(*vals):
            for v in vals:
                if v is None:
                    continue
                if isinstance(v, str) and not v.strip():
                    continue
                return v
            return None

        api_key = _pick(
            os.getenv("EMBEDDING_API_KEY"),
            vector_config.get("api_key"),
            vector_config.get("key"),
            os.getenv("LLM_API_KEY"),
            (config or {}).get("llm", {}).get("api_key"),
        )

        base_url = _pick(
            os.getenv("EMBEDDING_BASE_URL"),
            vector_config.get("base_url"),
            vector_config.get("url2"),
            vector_config.get("url"),
            (config or {}).get("llm", {}).get("base_url"),
        )

        try:
            embedder = OpenAIEmbedder(
                api_key=api_key or "",
                model=vector_config.get('model', 'text-embedding-3-small'),
                base_url=base_url,
                cache_dir=cache_dir
            )
        except Exception as e:
            print(f"[Error] Failed to initialize embedder: {e}, falling back to baseline")
            return select_and_canonicalize_norms(
                kg_connector, class_tags, query_plan, query=None, config=None
            )

        # 3. 向量化
        query_embedding = embedder.embed(query)

        # 构建约束文本（expression + description）
        constraint_texts = [
            f"{c.get('expression') or ''} {c.get('description') or ''}"
            for c, dist in constraints_with_dist
        ]
        constraint_embeddings = embedder.embed_batch(constraint_texts)

        # 4. 计算相似度
        similarities = [
            cosine_similarity_manual(query_embedding, c_emb)
            for c_emb in constraint_embeddings
        ]

        # 5. 混合评分（四维：向量 + 距离 + 类型 + 类相关性）
        weights = retrieval_config.get('weights', {
            'vector_sim': 0.4,
            'structure_dist': 0.4,
            'type_bonus': 0.2
        })
        type_priorities = retrieval_config.get('type_priorities', {
            'Definition': 1.0,
            'Rule': 0.8,
            'default': 0.3
        })
        distance_penalty = retrieval_config.get('distance_penalty_per_hop', 0.25)

        scored_constraints = []
        for (constraint_dict, dist), sim in zip(constraints_with_dist, similarities):
            # 距离分数（线性惩罚）
            dist_score = max(0.0, 1.0 - dist * distance_penalty)

            # 类型加成
            ctype = constraint_dict.get('constraint_type', '')
            type_priority = type_priorities.get(ctype, type_priorities.get('default', 0.3))

            # 超级加成：自身的 Definition
            if dist == 0 and ctype == 'Definition':
                type_priority *= 1.5

            # 三维基础分
            final_score = (
                    weights['vector_sim'] * sim +
                    weights['structure_dist'] * dist_score +
                    weights['type_bonus'] * type_priority
            )

            # ✅ 第四维：类相关性加减分
            relevance_bonus = _hybrid_class_relevance_score(constraint_dict, class_tags_upper)
            final_score += relevance_bonus

            scored_constraints.append((constraint_dict, dist, sim, final_score, relevance_bonus))

        # 6. 排序并截断
        scored_constraints.sort(key=lambda x: x[3], reverse=True)  # 按 final_score 降序

        # ✅ 为 meta:def 预留名额：约束占 top_k - meta_slots，meta:def 占 meta_slots
        meta_norms = _build_meta_def_norms(norm_context, kg_connector, class_tags)
        meta_slots = min(len(meta_norms), max(2, top_k // 3))  # 至少 2 个，至多 1/3
        constraint_slots = top_k - meta_slots

        top_constraints = scored_constraints[:max(1, constraint_slots)]

        # 7. 规范化（使用 Cypher 返回的完整字段）
        from autovis.kg.neo4j_connector import KGConstraint

        norms = []
        for constraint_dict, dist, sim, score, rel_bonus in top_constraints:
            # ✅ 使用 Cypher 返回的完整字段构造 KGConstraint
            kg_constraint = KGConstraint(
                norm_id=constraint_dict.get('id'),
                cid=constraint_dict.get('cid'),
                title=constraint_dict.get('expression', '')[:50],
                constraint_type=constraint_dict.get('constraint_type'),
                id_type=constraint_dict.get('id_type'),
                is_active=True,
                expression=constraint_dict.get('expression'),
                value=constraint_dict.get('value'),
                scope_path=constraint_dict.get('scope'),
                targets=constraint_dict.get('targets_json'),
                references=constraint_dict.get('references'),
                section_iri=None,
                applies_to_class=constraint_dict.get('applies_to_class'),
                constrains=None,
                hop_distance=dist
            )

            norm = canonicalize(kg_constraint)

            # 附加调试信息
            norm.metadata = {
                'distance': dist,
                'vector_similarity': round(sim, 3),
                'final_score': round(score, 3),
                'relevance_bonus': round(rel_bonus, 3),
                'applies_to_class': constraint_dict.get('applies_to_class'),
            }
            norms.append(norm)

        # 8. ✅ 注入 meta:def norms（放在约束之后）
        norms.extend(meta_norms[:meta_slots])

        # 9. Debug dump
        if config.get('run', {}).get('dump_prompts', False):
            debug_info = {
                'strategy': 'hybrid',
                'query': query,
                'focus_tags': class_tags,
                'candidates_count': len(constraints_with_dist),
                'top_k': top_k,
                'constraint_slots': constraint_slots,
                'meta_slots_used': min(meta_slots, len(meta_norms)),
                'scoring_details': [
                    {
                        'rank': i + 1,
                        'constraint_id': c['id'],
                        'constraint_type': c.get('constraint_type'),
                        'applies_to_class': c.get('applies_to_class'),
                        'expression': (c.get('expression') or '')[:100],
                        'distance': dist,
                        'vector_similarity': round(sim, 4),
                        'relevance_bonus': round(rel_bonus, 4),
                        'final_score': round(score, 4),
                    }
                    for i, (c, dist, sim, score, rel_bonus) in enumerate(top_constraints)
                ],
                'meta_def_norms': [
                    {'norm_id': m.norm_id, 'scope': m.scope, 'requirement': (m.requirement or '')[:100]}
                    for m in meta_norms[:meta_slots]
                ],
            }

            output_dir = config.get('paths', {}).get('output_json_dir', 'data/output_json')
            debug_file = Path(output_dir) / 'prompts' / 'norm_retrieval_debug.json'
            debug_file.parent.mkdir(parents=True, exist_ok=True)

            import json
            with open(debug_file, 'w', encoding='utf-8') as f:
                json.dump(debug_info, f, indent=2, ensure_ascii=False)

            print(f"[Debug] Norm retrieval details saved to {debug_file}")

        return norms

    else:
        raise ValueError(f"Unknown retrieval strategy: {strategy}")