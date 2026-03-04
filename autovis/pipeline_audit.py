from __future__ import annotations
from autovis.kg.neo4j_connector import MetaModelConnector
from autovis.linking.meta_model_linker import MetaModelLinker, LinkedConcept
from autovis.abox.arxml_index import ARXMLFactIndex, Fact
from autovis.validation.validator import CitationValidator, ValidationReport
from autovis.norms.canonicalize import select_and_canonicalize_norms, CanonicalNorm, canonicalize
from autovis.generation.claim_generator import ClaimGenerator, QueryPlanner
from autovis.generation.models import QueryPlan
from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import copy
import re
import sqlite3
import yaml

@dataclass
class AuditRunResult:
    system: str
    answer: Any
    facts: List[Any]
    norms: List[Any]
    validation: Any
    validation_facts: Optional[Any] = None
    validation_norms: Optional[Any] = None
    fact_index: Optional[Any] = None
    norm_index: Optional[Dict[str, Any]] = None
    linker_concepts: Optional[List[Any]] = None
    query_plan: Optional[Any] = None
    inferred_class_tags: Optional[List[str]] = None  # ✅ 新增：KG 推断的 class_tags




class AuditPipeline:
    """End-to-end: q + ARXML + KG(TBox+K) -> auditable answer."""

    def __init__(self, config_path: str = "config/config.yaml"):
        self.config_path = config_path
        from autovis.config import load_config
        self.config = load_config(config_path)

        # ✅ 在创建任何 OpenAI client 之前，把 key/base_url 写入环境变量
        #    这样 claim_generator.py / validator.py / canonicalize.py 里的 OpenAI() 都能自动读到
        import os as _os

        # LLM（chat/completions）
        _llm_key = getattr(self.config.llm, "api_key", None)
        _llm_base = getattr(self.config.llm, "base_url", None)
        if _llm_key and not _os.environ.get("OPENAI_API_KEY"):
            _os.environ["OPENAI_API_KEY"] = _llm_key
        if _llm_base and not _os.environ.get("OPENAI_BASE_URL"):
            _os.environ["OPENAI_BASE_URL"] = _llm_base

        # Embedding（hybrid norm rerank 用；优先使用 retrieval.vector 的独立配置）
        _vec = getattr(getattr(self.config, "retrieval", None), "vector", None)
        _emb_key = getattr(_vec, "api_key", None) if _vec else None
        _emb_base = getattr(_vec, "base_url", None) if _vec else None
        if _emb_key and not _os.environ.get("EMBEDDING_API_KEY"):
            _os.environ["EMBEDDING_API_KEY"] = _emb_key
        if _emb_base and not _os.environ.get("EMBEDDING_BASE_URL"):
            _os.environ["EMBEDDING_BASE_URL"] = _emb_base

        # 缓存：B2 baseline 需要一个“全量 norms chunk 池”
        self._b2_norm_pool_cache: Optional[List[CanonicalNorm]] = None

        self.kg = MetaModelConnector(config_path=config_path)
        self.linker = MetaModelLinker(self.kg)
        self.planner = QueryPlanner(config_path=config_path)
        self.generator = ClaimGenerator(config_path=config_path)
        self.validator = CitationValidator(config_path=config_path, support_mode="llm_judge")

    def _load_yaml_cfg(self) -> Dict[str, Any]:
        if yaml is None:
            return {}
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}
    def _trim_answer_keep_only(self, answer, keep: str):
        """
        keep: 'facts' or 'norms'
        返回一个 deepcopy(answer)，并把另一侧引用清空，方便复用现有 validator 计算分通道 precision
        """
        a = copy.deepcopy(answer)
        for c in getattr(a, "claims", []) or []:
            if keep == "facts":
                c.norm_refs = []
            elif keep == "norms":
                c.fact_refs = []
        return a
    def _rank_chunks(self, chunks: List[Dict[str, Any]], terms: List[str], topk: int) -> List[Dict[str, Any]]:
        """
        Naive RAG 用：按 term 词面命中打分，返回 topk
        """
        terms = [t for t in (terms or []) if t and isinstance(t, str)]
        if not terms:
            return chunks[:topk]
        def score(text: str) -> int:
            s = (text or "").lower()
            return sum(s.count(t.lower()) for t in terms)
        ranked = sorted(chunks, key=lambda x: score(x.get("text", "")), reverse=True)
        return ranked[:topk]

    def _safe_sql(self, sql: str) -> str:
        """
        Allow a single trailing semicolon, but disallow multi-statement SQL.
        Also disallow comments and any non-SELECT.
        """
        sql = (sql or "").strip()

        # 去掉 ```sql ``` 围栏
        sql = re.sub(r"^\s*```(?:sql)?\s*", "", sql, flags=re.I)
        sql = re.sub(r"\s*```\s*$", "", sql).strip()

        # 先裁剪：只保留第一条语句（防止 LLM 把解释写在分号后面）
        sql, _rest = self._split_first_statement(sql)

        # 允许末尾一个分号（裁剪后理论上不会有；防御性保留）
        sql = re.sub(r";\s*$", "", sql).strip()

        # 若仍有未加引号分号（多语句）则拒绝
        if self._contains_unquoted_semicolon(sql):
            raise ValueError("SQL contains ';' (disallowed; only a single statement allowed)")

        # 禁止注释（避免绕过）
        if "--" in sql or "/*" in sql:
            raise ValueError("SQL contains comments (disallowed)")

        # 只允许 SELECT
        if not re.match(r"(?is)^\s*select\b", sql):
            raise ValueError("Only SELECT is allowed")

        # 禁止危险关键字
        if re.search(r"(?i)\b(drop|update|delete|insert|alter|create|pragma|attach|detach)\b", sql):
            raise ValueError("Dangerous SQL keyword detected")

        return sql

    @staticmethod
    def _split_first_statement(sql: str):
        """Split at the first semicolon that is NOT inside quotes."""
        in_single = False
        in_double = False
        i = 0
        while i < len(sql):
            ch = sql[i]
            if ch == "'" and not in_double:
                # handle escaped '' in SQL
                if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single = not in_single
            elif ch == '"' and not in_single:
                # handle escaped "" (rare but safe)
                if in_double and i + 1 < len(sql) and sql[i + 1] == '"':
                    i += 2
                    continue
                in_double = not in_double
            elif ch == ";" and not in_single and not in_double:
                return sql[:i].strip(), sql[i + 1:].strip()
            i += 1
        return sql.strip(), ""

    @staticmethod
    def _contains_unquoted_semicolon(sql: str) -> bool:
        stmt, rest = AuditPipeline._split_first_statement(sql)
        # 如果 split 后 rest 为空，说明没有未加引号的分号
        return bool(rest)

    def _cfg_to_dict(self) -> dict:
        """将 AppConfig 转为 canonicalize 期望的字典格式（保持与 main.py 口径一致）"""
        cfg = self.config
        vec = cfg.retrieval.vector

        # canonicalize.py 会优先读 retrieval.vector.api_key/base_url/url2/url，
        # 其次读 llm.base_url；因此这里把这些字段都补齐。
        base_url = getattr(vec, "base_url", None)

        return {
            "retrieval": {
                "strategy": getattr(self, "_norm_strategy_override", None) or cfg.retrieval.strategy,
                "max_inheritance_hops": cfg.retrieval.max_inheritance_hops,
                "distance_penalty_per_hop": cfg.retrieval.distance_penalty_per_hop,
                "vector": {
                    "model": vec.model,
                    "cache_enabled": vec.cache_enabled,
                    "cache_dir": vec.cache_dir,
                    "api_key": getattr(vec, "api_key", None),
                    "base_url": base_url,
                    # 兼容字段（canonicalize 会尝试 url2/url）
                    "url2": base_url,
                    "url": base_url,
                },
                "weights": dict(cfg.retrieval.weights),
                "type_priorities": dict(cfg.retrieval.type_priorities),
            },
            "llm": {
                "api_key": cfg.llm.api_key,
                "base_url": cfg.llm.base_url,
                "model": getattr(cfg.llm, "model", None),
            },
            "paths": {"output_json_dir": cfg.paths.output_json_dir},
            "run": {"dump_prompts": getattr(cfg.run, "dump_prompts", False)},
        }

    def _build_meta_attr_desc(self, focus_tags: List[str], default_class: str) -> Dict[str, List[Dict[str, str]]]:
        """
        近似 main.py 的 Pool-A：为 focus_tags 收集 Attribute.description，供 canonicalize 生成 meta:def。
        返回格式：{KG_CLASS_TAG: [{"xml_tag": "...", "description": "..."}, ...], ...}
        """
        out: Dict[str, List[Dict[str, str]]] = {}
        for t in (focus_tags or []):
            try:
                a = self.kg.get_attribute_by_xml_tag(t)
            except Exception:
                a = None
            if not a:
                continue
            desc = (a.get("description") or "").strip()
            if not desc:
                continue
            cls = (a.get("parentClass") or default_class or "").strip() or default_class
            out.setdefault(cls, []).append({
                "xml_tag": a.get("xml_tag") or t,
                "description": desc,
            })
        return out

    @staticmethod
    def _dedupe_parent_child_facts(
            facts: List,
            keep_context_parent_tags: Optional[set] = None,
            compact_parent_chars: int = 900,
    ) -> List:
        """
        对齐 main.py 的 _dedupe_parent_child_facts：
        基于 XPath 祖先关系去冗余，保留关键实体的 compact context。
        """
        if not facts:
            return facts

        if keep_context_parent_tags is None:
            keep_context_parent_tags = {
                "APPLICATION-SW-COMPONENT-TYPE",
                "SWC-INTERNAL-BEHAVIOR",
                "RUNNABLE-ENTITY",
            }

        # de-dup by fact_id
        uniq, seen_ids = [], set()
        for f in facts:
            fid = getattr(f, "fact_id", None) or str(id(f))
            if fid in seen_ids:
                continue
            seen_ids.add(fid)
            uniq.append(f)
        facts = uniq

        # collect xpaths
        xps = [(getattr(f, "xpath", "") or "").rstrip("/") for f in facts]

        # mark parents
        is_parent = [False] * len(facts)
        for i, xp_i in enumerate(xps):
            if not xp_i:
                continue
            prefix = xp_i + "/"
            for j, xp_j in enumerate(xps):
                if i != j and xp_j and xp_j.startswith(prefix):
                    is_parent[i] = True
                    break

        # compact or drop
        import re as _re
        out = []
        for idx, f in enumerate(facts):
            if is_parent[idx]:
                tag = (getattr(f, "tag", "") or "").strip()
                if tag in keep_context_parent_tags:
                    # compact: keep header + first N chars
                    xml_text = getattr(f, "xml", None) or getattr(f, "text", None) or ""
                    m = _re.search(r"<SHORT-NAME>\s*(.*?)\s*</SHORT-NAME>", xml_text, flags=_re.DOTALL)
                    sn = m.group(1).strip() if m else ""
                    header = f"[PARENT-CONTEXT] tag={tag} xpath={getattr(f, 'xpath', '')}"
                    if sn:
                        header += f" SHORT-NAME={sn}"
                    header += "\n(children omitted; see child facts)\n"
                    body = xml_text[:compact_parent_chars] + "..." if len(xml_text) > compact_parent_chars else xml_text
                    try:
                        f.text = header + body
                        f.xml = header + body
                    except Exception:
                        pass
                    out.append(f)
                # else: drop redundant ancestor
            else:
                out.append(f)
        return out

    def _build_tag_priority_from_kg(self, tags: List[str], root_type: str, plan=None) -> Dict[str, float]:
        """
        对齐 main.py 的 _build_tag_priority_from_kg：
        用 KG 的 class description / attribute description / definition constraints 信号补权重。
        """
        profile = (getattr(plan, "profile", None) or "").strip().lower() if plan else ""
        pri: Dict[str, float] = {}
        for t in (tags or []):
            score = 0.0

            # 1) Class meta-model definition
            try:
                cd = self.kg.get_class_definition(t)
            except Exception:
                cd = None
            if cd:
                if (cd.get("class_description") or "").strip():
                    score += 4.0
                attrs = cd.get("attributes") or []
                if any((a.get("description") or "").strip() for a in attrs):
                    score += 1.0

            # 2) Attribute definition
            try:
                ad = self.kg.get_attribute_by_xml_tag(t)
            except Exception:
                ad = None
            if ad and (ad.get("description") or "").strip():
                score += 4.0

            # 3) Definition constraints
            try:
                if self.kg.has_definition_constraints(t, include_inherited=True):
                    score += (0.5 if profile == "compliance_check" else 3.0)
            except Exception:
                pass

            pri[t] = score
        return pri

    def _get_b2_global_norm_pool(self, limit: int = 5000) -> List[CanonicalNorm]:
        """
        B2 baseline：构建"全量 norms chunk 池"（不 scoped、不 typed rerank）。
        """
        if self._b2_norm_pool_cache is not None:
            return self._b2_norm_pool_cache

        try:
            raw_cons = self.kg.get_all_constraints(limit=limit)
        except Exception:
            raw_cons = []

        norms: List[CanonicalNorm] = []
        seen = set()
        for c in (raw_cons or []):
            # ✅ get_all_constraints 返回 KGConstraint 对象，直接传入
            nid = c.norm_id
            if not nid or nid in seen:
                continue
            seen.add(nid)
            try:
                norms.append(canonicalize(c))
            except Exception:
                continue

        self._b2_norm_pool_cache = norms
        return norms

    # 替换 run() 的签名和 planner 逻辑（第 323-370 行整块替换）
    def run(
            self,
            question: str,
            arxml_path: str,
            root_type: str = "APPLICATION-SW-COMPONENT-TYPE",
            top_k_concepts: int = 5,
            top_k_facts_per_tag: int = 4,
            max_norms: int = 20,
            override_norms: Optional[List[Any]] = None,
            use_planner: bool = True,
            system: str = "hybrid",
            shared_plan: Optional[Any] = None,  # ✅ 新增：外部传入共享 plan
            shared_concepts: Optional[List[Any]] = None,  # ✅ 新增：外部传入共享 linker 结果
            retrieval_override: Optional[Dict[str, Any]] = None,  # ✅ Budget Sweep：检索参数 override
    ) -> AuditRunResult:

        # Task-0: linking（优先使用共享结果）
        if shared_concepts is not None:
            concepts = shared_concepts
        else:
            concepts = self.linker.link(question, top_k=top_k_concepts)
        aligned = [c.__dict__ for c in concepts]

        # FactBank（共享）
        cfg = self._load_yaml_cfg()
        run_cfg = (cfg.get("run") or {})
        entity_cfg = cfg.get("entity")
        factbank_mode = run_cfg.get("factbank_mode")
        if not factbank_mode:
            factbank_mode = "entity" if entity_cfg else "full"

        fact_index = ARXMLFactIndex.from_file(arxml_path)
        fact_index.build(mode=factbank_mode, entity_cfg=entity_cfg)

        # Stage-1 plan（优先使用共享结果）
        if shared_plan is not None:
            plan = shared_plan
        elif use_planner:
            available_tags = sorted(getattr(fact_index, "by_tag", {}).keys())[:100]
            try:
                plan = self.planner.plan(question=question, available_tags=available_tags)
            except Exception:
                plan = None
        else:
            plan = None

        if plan is None:
            focus_tags = [c.xml_tag for c in concepts if getattr(c, "xml_tag", None)]
            plan = QueryPlan(
                profile="open_search",
                focus_tags=(focus_tags[:10] if focus_tags else []),
                terms=[],
                top_k_facts_per_tag=top_k_facts_per_tag,
                topk_norms=max_norms,
            )

        # 分发到不同 system
        if system == "hybrid":
            return self._run_hybrid(question, root_type, concepts, aligned, fact_index, plan, override_norms,
                                    retrieval_override=retrieval_override)
        if system == "b1_direct":
            return self._run_b1_direct(question, root_type, concepts, aligned, fact_index, plan, override_norms)
        if system == "b2_naive_rag":
            return self._run_b2_naive_rag(question, root_type, concepts, aligned, fact_index, plan, override_norms)
        if system == "b3_text2sql":
            return self._run_b3_text2sql(question, root_type, concepts, aligned, fact_index, plan)
        raise ValueError(f"Unknown system: {system}")

    def _run_hybrid(self, question, root_type, concepts, aligned, fact_index, plan, override_norms,
                    retrieval_override=None):
        tags = list(getattr(plan, "focus_tags", []) or [])
        if not tags:
            tags = [c.xml_tag for c in concepts if getattr(c, "xml_tag", None)]
        if not tags:
            tags = ["APPLICATION-SW-COMPONENT-TYPE", "P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"]

        terms = list(getattr(plan, "terms", []) or [])

        tag_priority = self._build_tag_priority_from_kg(tags, root_type, plan=plan)
        if not tag_priority:
            tag_priority = self._build_tag_priority_from_kg(tags, root_type)

        facts = fact_index.find_by_tags_ranked(
            tags=tags,
            top_k_per_tag=int(getattr(plan, "top_k_facts_per_tag", 4) or 4),
            terms=terms,
            tag_priority=tag_priority,
        )
        facts = self._dedupe_parent_child_facts(facts)

        # ✅ 关键修复：结构驱动 KG 推断（对齐 main.py）
        if override_norms is not None:
            norms = override_norms
            inferred_class_tags = []
        else:
            # 先用 linker 的 Class 概念做种子
            seed_class_tags = [c.xml_tag for c in concepts if
                               getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not seed_class_tags:
                seed_class_tags = [root_type]

            # ✅ 结构驱动扩展（对齐 main.py 的 _infer_kg_classes_via_arxml_structure）
            inferred_class_tags, meta_attr_desc = self._infer_class_tags_structure_driven(
                fact_index=fact_index,
                root_type=root_type,
                focus_tags=tags,
            )
            if not inferred_class_tags:
                inferred_class_tags = seed_class_tags

            norm_context = {
                "root_type": root_type,
                "class_tags": inferred_class_tags,
                "focus_tags": tags,
                "terms": terms,
                "meta_attr_desc": meta_attr_desc,
            }

            # ✅ Budget Sweep：先构造 cfg_dict，再注入 retrieval override
            _cfg_dict = self._cfg_to_dict()
            if retrieval_override:
                _cfg_dict["retrieval"].update(retrieval_override)

            norms = select_and_canonicalize_norms(
                kg_connector=self.kg,
                class_tags=inferred_class_tags,  # ✅ 用扩展后的 class_tags
                query_plan=plan,
                query=question,
                config=_cfg_dict,
                norm_context=norm_context,
            )

        norm_index = {n.norm_id: n for n in norms}

        answer = self.generator.generate(
            question=question, facts=facts, norms=norms, aligned_concepts=aligned,
        )
        if answer is None:
            raise RuntimeError("LLM generation failed.")

        report = self.validator.validate(answer, fact_index, norm_index)
        report_f = self.validator.validate(self._trim_answer_keep_only(answer, "facts"), fact_index, norm_index)
        report_n = self.validator.validate(self._trim_answer_keep_only(answer, "norms"), fact_index, norm_index)

        return AuditRunResult(
            system="hybrid",
            answer=answer, facts=facts, norms=norms,
            validation=report, validation_facts=report_f, validation_norms=report_n,
            fact_index=fact_index, norm_index=norm_index,
            linker_concepts=concepts, query_plan=plan,
            inferred_class_tags=inferred_class_tags,  # ✅ 暴露给 runner
        )

    def _run_b1_direct(self, question, root_type, concepts, aligned, fact_index, plan, override_norms):
        """
        B1: Direct context
        - 证据仍可用同样的 retrieval（控制模型容量）
        - 关键差异：generation 不做 facts/norms 显式分区，也不强制 dual-citation
        """
        tags = list(getattr(plan, "focus_tags", []) or [])
        if not tags:
            tags = [c.xml_tag for c in concepts if getattr(c, "xml_tag", None)]
        terms = list(getattr(plan, "terms", []) or [])

        tag_priority = self._build_tag_priority_from_kg(tags, root_type, plan=plan)
        if not tag_priority:
            tag_priority = self._build_tag_priority_from_kg(tags or [], root_type)

        facts = fact_index.find_by_tags_ranked(
            tags=(tags or ["APPLICATION-SW-COMPONENT-TYPE"]),
            top_k_per_tag=int(getattr(plan, "top_k_facts_per_tag", 4) or 4),
            terms=terms,
            tag_priority=tag_priority,
        )

        if override_norms is not None:
            norms = override_norms
        else:
            class_tags = [c.xml_tag for c in concepts if
                          getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not class_tags:
                class_tags = [root_type]
            # ✅ B1 强制 baseline 策略：纯结构检索，不做向量 rerank，不注入 meta:def
            b1_config = self._cfg_to_dict()
            b1_config["retrieval"]["strategy"] = "baseline"
            norms = select_and_canonicalize_norms(
                self.kg, class_tags, plan,
                query=None,  # baseline 不需要 query embedding
                config=b1_config,
                norm_context=None,  # baseline 不需要 norm_context
            )

        norm_index = {n.norm_id: n for n in norms}

        # ✅ baseline generation：single-channel
        answer = self.generator.generate_single_channel(
            question=question,
            facts=facts,
            norms=norms,
            aligned_concepts=aligned,
            style="direct_context",
        )
        if answer is None:
            raise RuntimeError("LLM generation failed (B1).")

        report = self.validator.validate(answer, fact_index, norm_index)
        report_f = self.validator.validate(self._trim_answer_keep_only(answer, "facts"), fact_index, norm_index)
        report_n = self.validator.validate(self._trim_answer_keep_only(answer, "norms"), fact_index, norm_index)

        return AuditRunResult(
            system="b1_direct",
            answer=answer,
            facts=facts,
            norms=norms,
            validation=report,
            validation_facts=report_f,
            validation_norms=report_n,
            fact_index=fact_index,
            norm_index=norm_index,
            linker_concepts=concepts,
            query_plan=plan,
        )

    def _run_b2_naive_rag(self, question, root_type, concepts, aligned, fact_index, plan, override_norms):
        """
        B2: Naive RAG（论文 baseline 口径）
        - norms：作为“通用文本 chunk”做检索（不 typed、不 schema-scoped）
        - facts + norms 合并成单一 chunk 池，词面命中取 topk，再 single-channel 生成
        """
        # candidate facts: 更宽松一点（多取一些再做 naive rank）
        tags = sorted(list(getattr(fact_index, "by_tag", {}).keys()))[:100]
        terms = list(getattr(plan, "terms", []) or [])
        facts_pool = fact_index.find_by_tags_ranked(
            tags=tags,
            top_k_per_tag=2,  # pool
            terms=terms,
            tag_priority=None,
        )

        # norms pool（✅ 改为 scoped：基于 linker 的 class_tags，用 baseline 策略检索）
        if override_norms is not None:
            norms_pool = override_norms
        else:
            # 用 linker 的 Class 概念做 scope（不做 KG 结构驱动扩展，保持 naive）
            class_tags = [c.xml_tag for c in concepts if
                          getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not class_tags:
                class_tags = [root_type]
            # ✅ baseline 策略：纯 Cypher 检索，不做向量 rerank
            b2_config = self._cfg_to_dict()
            b2_config["retrieval"]["strategy"] = "baseline"
            norms_pool = select_and_canonicalize_norms(
                self.kg, class_tags, plan,
                query=None,  # baseline 不需要 query embedding
                config=b2_config,
                norm_context=None,  # baseline 不需要 norm_context
            )

        # 合并成 chunk 池（保持 id，便于映射回 fact_refs/norm_refs）
        chunks = []
        for f in facts_pool:
            chunks.append({"kind": "fact", "id": f.fact_id, "text": f.text, "obj": f})
        for n in norms_pool:
            txt = (getattr(n, "title", "") or "") + "\n" + (getattr(n, "requirement", "") or "") + "\n" + str(
                getattr(n, "raw", "") or "")
            chunks.append({"kind": "norm", "id": n.norm_id, "text": txt, "obj": n})

        topk = int(getattr(plan, "topk_norms", 20) or 20) + int(getattr(plan, "top_k_facts_per_tag", 4) or 4) * 5
        picked = self._rank_chunks(chunks, terms, topk=topk)

        # 还原成 facts/norms（供 AnswerBundle 输出用）
        facts = [c["obj"] for c in picked if c["kind"] == "fact"]
        norms = [c["obj"] for c in picked if c["kind"] == "norm"]
        norm_index = {n.norm_id: n for n in norms}

        answer = self.generator.generate_single_channel(
            question=question,
            facts=facts,
            norms=norms,
            aligned_concepts=aligned,
            style="naive_rag",
        )
        if answer is None:
            raise RuntimeError("LLM generation failed (B2).")

        report = self.validator.validate(answer, fact_index, norm_index)
        report_f = self.validator.validate(self._trim_answer_keep_only(answer, "facts"), fact_index, norm_index)
        report_n = self.validator.validate(self._trim_answer_keep_only(answer, "norms"), fact_index, norm_index)

        return AuditRunResult(
            system="b2_naive_rag",
            answer=answer,
            facts=facts,
            norms=norms,
            validation=report,
            validation_facts=report_f,
            validation_norms=report_n,
            fact_index=fact_index,
            norm_index=norm_index,
            linker_concepts=concepts,
            query_plan=plan,
        )

    def _run_b3_text2sql(self, question, root_type, concepts, aligned, fact_index, plan):
        """
        B3: Text-to-SQL (+ explanation)
        - 用 SQLite relationalized view 执行检索（executable）
        - 不显式引入 norms（符合论文描述的局限）
        """
        # 1) build sqlite table from ALL facts
        conn = sqlite3.connect(":memory:")
        cur = conn.cursor()
        cur.execute("CREATE TABLE facts (fact_id TEXT, tag TEXT, xpath TEXT, text TEXT, xml TEXT)")
        # 如果 facts 很多，插入可能慢：最小实现先插 topN（可按需调整）
        all_facts = list(fact_index.by_id.values())
        for f in all_facts:
            cur.execute(
                "INSERT INTO facts (fact_id, tag, xpath, text, xml) VALUES (?,?,?,?,?)",
                (f.fact_id, f.tag, f.xpath, f.text, f.xml),
            )
        conn.commit()

        # 2) LLM -> SQL
        schema_hint = "facts(fact_id TEXT, tag TEXT, xpath TEXT, text TEXT, xml TEXT)"
        sql_raw = self.generator.plan_sql(question=question, schema_hint=schema_hint)
        try:
            sql = self._safe_sql(sql_raw)
        except ValueError as e:
            print(f"   [B3] Text2SQL: invalid SQL from LLM ({e}); returning unknown fallback")
            from autovis.generation.models import AnswerBundle as _AB, Claim as _C
            fallback_answer = _AB(
                answer="Invalid SQL returned by the LLM after safety checks. "
                       "Unable to answer based on Text-to-SQL retrieval alone.",
                decision="unknown",
                claims=[_C(
                    claim_id="B3F0",
                    text=f"SQL rejected by safety filter: {str(e)}",
                    kind="reason",
                    fact_refs=[],
                    norm_refs=[],
                )],
                aligned_concepts=aligned or [],
            )
            report = self.validator.validate(fallback_answer, fact_index, {})
            return AuditRunResult(
                system="b3_text2sql",
                answer=fallback_answer,
                facts=[],
                norms=[],
                validation=report,
                validation_facts=None,
                validation_norms=None,
                fact_index=fact_index,
                norm_index={},
                linker_concepts=concepts,
                query_plan=plan,
            )

        # 3) execute + fetch
        try:
            rows = cur.execute(sql).fetchmany(50)
        except Exception as e:
            rows = []
        finally:
            conn.close()

        # 4) map rows -> facts subset
        # 约定：prompt 要求 SELECT fact_id,...；如果没有 fact_id 列，就退化为取空
        fact_ids = []
        for r in rows:
            if not r:
                continue
            # 粗暴取第一列当 fact_id
            if isinstance(r[0], str) and r[0].startswith("F:"):
                fact_ids.append(r[0])
        facts = [fact_index.by_id[fid] for fid in fact_ids if fid in fact_index.by_id]

        # ✅ B3 鲁棒性：SQL 查不到结果时返回兜底回答，避免 LLM 幻觉
        if not facts:
            print("   [B3] Text2SQL: SQL returned no matching facts; returning unknown fallback")
            from autovis.generation.models import AnswerBundle as _AB, Claim as _C
            fallback_answer = _AB(
                answer="SQL query returned no matching facts from the ARXML FactBank. "
                       "Unable to answer based on Text-to-SQL retrieval alone.",
                decision="unknown",
                claims=[_C(
                    claim_id="B3F1",
                    text="No facts retrieved via SQL execution.",
                    kind="reason",
                    fact_refs=[],
                    norm_refs=[],
                )],
                aligned_concepts=aligned or [],
            )
            report = self.validator.validate(fallback_answer, fact_index, {})
            return AuditRunResult(
                system="b3_text2sql",
                answer=fallback_answer,
                facts=[],
                norms=[],
                validation=report,
                validation_facts=None,
                validation_norms=None,
                fact_index=fact_index,
                norm_index={},
                linker_concepts=concepts,
                query_plan=plan,
            )

        # 5) generate (NormBank empty -> 走 id-based fallback)
        print("   [B3] Text2SQL baseline: NormBank intentionally empty (by design)")
        answer = self.generator.generate(
            question=question,
            facts=facts,
            norms=[],
            aligned_concepts=aligned,
        )
        if answer is None:
            raise RuntimeError("LLM generation failed (B3).")

        norm_index = {}
        report = self.validator.validate(answer, fact_index, norm_index)
        report_f = self.validator.validate(self._trim_answer_keep_only(answer, "facts"), fact_index, norm_index)

        return AuditRunResult(
            system="b3_text2sql",
            answer=answer,
            facts=facts,
            norms=[],
            validation=report,
            validation_facts=report_f,
            validation_norms=None,
            fact_index=fact_index,
            norm_index=norm_index,
            linker_concepts=concepts,
            query_plan=plan,
        )

    def _infer_class_tags_structure_driven(
            self, fact_index, root_type: str, focus_tags: List[str]
    ) -> tuple:
        """
        对齐 main.py 的结构驱动 KG 推断。
        从 fact_index 的 ARXML 结构出发，递归扩展 KG class_tags。
        返回 (class_tags_ordered, meta_attr_desc)
        """
        from collections import deque, defaultdict
        import xml.etree.ElementTree as ET

        # 构建 observed_pairs（从 fact_index 的 root 元素）
        root = fact_index.root
        parent_map = {}
        for parent in root.iter():
            for child in list(parent):
                parent_map[child] = parent

        def _strip_ns(tag):
            return tag.split("}", 1)[-1] if tag and "}" in tag else tag

        observed = defaultdict(set)
        for elem in root.iter():
            tag = _strip_ns(elem.tag)
            parent = parent_map.get(elem)
            if parent is None:
                continue
            p_tag = _strip_ns(parent.tag)
            observed[p_tag].add((tag, None))
            grand = parent_map.get(parent)
            if grand is not None:
                gp_tag = _strip_ns(grand.tag)
                observed[gp_tag].add((tag, p_tag))

        # BFS 递归扩展
        visited = set()
        class_tags_ordered = []
        class_tags_set = set()
        meta_attr_desc = defaultdict(list)
        _seen_attr_desc = set()

        def _push(kg_tag, arxml_key, depth):
            st = (kg_tag, arxml_key)
            if st in visited:
                return
            visited.add(st)
            q.append((kg_tag, arxml_key, depth))
            if kg_tag not in class_tags_set:
                class_tags_set.add(kg_tag)
                class_tags_ordered.append(kg_tag)

        # 解析 root
        root_def = None
        try:
            root_def = self.kg.get_class_definition(root_type)
        except Exception:
            pass
        root_kg_tag = (root_def or {}).get("class_tag") or root_type

        q = deque()
        _push(root_kg_tag, root_type, 0)

        for t in (focus_tags or []):
            try:
                d = self.kg.get_class_definition(t)
            except Exception:
                d = None
            if d:
                kg_tag = d.get("class_tag") or t
                _push(kg_tag, t, 0)

        max_depth = 6
        limit = 25
        while q and len(class_tags_ordered) < limit:
            kg_tag, arxml_key, depth = q.popleft()
            if depth >= max_depth:
                continue
            try:
                class_def = self.kg.get_class_definition(kg_tag)
            except Exception:
                class_def = None
            if not class_def:
                continue

            attrs = class_def.get("attributes") or []
            allowed = observed.get(arxml_key, set())
            if allowed:
                attrs = [a for a in attrs
                         if (a.get("xml_tag"), None) in allowed
                         or (a.get("xml_tag"), a.get("xml_wrapper_tag")) in allowed]

            for a in attrs:
                child_tag = a.get("xml_tag")
                desc = (a.get("description") or "").strip()
                if desc and child_tag:
                    key = (kg_tag, child_tag, a.get("xml_wrapper_tag") or "", desc)
                    if key not in _seen_attr_desc:
                        _seen_attr_desc.add(key)
                        meta_attr_desc[kg_tag].append({
                            "xml_tag": child_tag,
                            "xml_wrapper_tag": a.get("xml_wrapper_tag") or "",
                            "description": desc,
                        })

                if (a.get("target_type_label") or "") != "Class":
                    continue
                tgt_ident = a.get("target_xml_tag") or a.get("target_name")
                if not tgt_ident:
                    continue
                try:
                    tgt_def = self.kg.get_class_definition(tgt_ident)
                except Exception:
                    tgt_def = None
                if not tgt_def:
                    continue
                tgt_kg_tag = tgt_def.get("class_tag") or tgt_ident
                next_arxml_key = child_tag or tgt_kg_tag
                _push(tgt_kg_tag, next_arxml_key, depth + 1)

        return class_tags_ordered, dict(meta_attr_desc)

    def close(self):
        try:
            self.kg.close()
        except Exception:
            pass