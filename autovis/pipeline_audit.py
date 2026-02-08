from __future__ import annotations
from autovis.kg.neo4j_connector import MetaModelConnector
from autovis.linking.meta_model_linker import MetaModelLinker, LinkedConcept
from autovis.abox.arxml_index import ARXMLFactIndex, Fact
from autovis.norms.canonicalize import canonicalize, CanonicalNorm
from autovis.generation.claim_generator import ClaimGenerator
from autovis.validation.validator import CitationValidator, ValidationReport
from autovis.norms.canonicalize import select_and_canonicalize_norms  # ✅ 添加
from autovis.generation.claim_generator import ClaimGenerator, QueryPlanner  # ✅ 增加QueryPlanner
from autovis.generation.models import QueryPlan  # ✅ 增加
from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import copy
import re
import sqlite3

try:
    import yaml
except Exception:
    yaml = None

@dataclass
class AuditRunResult:
    system: str
    answer: Any  # AnswerBundle
    facts: List[Any]  # List[Fact]
    norms: List[Any]  # List[CanonicalNorm]

    validation: Any  # ValidationReport (overall)
    validation_facts: Optional[Any] = None  # ValidationReport (facts-only)
    validation_norms: Optional[Any] = None  # ValidationReport (norms-only)

    fact_index: Optional[Any] = None  # ARXMLFactIndex
    norm_index: Optional[Dict[str, Any]] = None  # norm_id -> CanonicalNorm



class AuditPipeline:
    """End-to-end: q + ARXML + KG(TBox+K) -> auditable answer."""

    def __init__(self, config_path: str = "config/config.yaml"):
        self.config_path = config_path
        # 新增：加载并保存完整配置
        from autovis.config import load_config
        self.config = load_config(config_path)  # 保存 AppConfig 对象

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
        B3 用：只允许单条 SELECT，避免危险语句
        """
        sql = (sql or "").strip()
        if not sql:
            raise ValueError("Empty SQL")
        if ";" in sql:
            raise ValueError("SQL contains ';' (disallowed)")
        if not re.match(r"(?is)^\s*select\s+", sql):
            raise ValueError("Only SELECT is allowed")
        bad = ["pragma", "attach", "detach", "drop", "delete", "update", "insert", "alter", "create", "replace"]
        low = sql.lower()
        if any(b in low for b in bad):
            raise ValueError("Disallowed keyword in SQL")
        return sql

    def _cfg_to_dict(self) -> dict:
        """将 AppConfig 转为 canonicalize 期望的字典格式"""
        cfg = self.config
        return {
            'retrieval': {
                'strategy': cfg.retrieval.strategy,
                'max_inheritance_hops': cfg.retrieval.max_inheritance_hops,
                'distance_penalty_per_hop': cfg.retrieval.distance_penalty_per_hop,
                'vector': {
                    'model': cfg.retrieval.vector.model,
                    'cache_enabled': cfg.retrieval.vector.cache_enabled,
                    'cache_dir': cfg.retrieval.vector.cache_dir
                },
                'weights': dict(cfg.retrieval.weights),
                'type_priorities': dict(cfg.retrieval.type_priorities)
            },
            'llm': {'api_key': cfg.llm.api_key},
            'paths': {'output_json_dir': cfg.paths.output_json_dir},
            'run': {'dump_prompts': getattr(cfg.run, 'dump_prompts', False)}
        }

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
            system: str = "hybrid",  # ✅ 新增：选择系统/基线
    ) -> AuditRunResult:

        # Task-0: linking（共享）
        concepts = self.linker.link(question, top_k=top_k_concepts)
        aligned = [c.__dict__ for c in concepts]

        # FactBank（共享，但 hybrid 按论文走 entity 模式）
        cfg = self._load_yaml_cfg()
        run_cfg = (cfg.get("run") or {})
        entity_cfg = cfg.get("entity")
        factbank_mode = run_cfg.get("factbank_mode")  # 你可以在 config.yaml 里加 run.factbank_mode: entity
        if not factbank_mode:
            # ✅ 最小策略：有 entity_cfg 就默认 entity，否则 full
            factbank_mode = "entity" if entity_cfg else "full"

        fact_index = ARXMLFactIndex.from_file(arxml_path)
        fact_index.build(mode=factbank_mode, entity_cfg=entity_cfg)

        # Stage-1 plan（共享）
        plan = None
        if use_planner:
            available_tags = sorted(getattr(fact_index, "by_tag", {}).keys())[:100]
            try:
                plan = self.planner.plan(question=question, available_tags=available_tags)
            except Exception:
                plan = None

        if plan is None:
            # fallback plan（保持你原逻辑）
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
            return self._run_hybrid(question, root_type, concepts, aligned, fact_index, plan, override_norms)

        if system == "b1_direct":
            return self._run_b1_direct(question, root_type, concepts, aligned, fact_index, plan, override_norms)

        if system == "b2_naive_rag":
            return self._run_b2_naive_rag(question, root_type, concepts, aligned, fact_index, plan, override_norms)

        if system == "b3_text2sql":
            return self._run_b3_text2sql(question, root_type, concepts, aligned, fact_index, plan)

        raise ValueError(f"Unknown system: {system}")

    def _run_hybrid(self, question, root_type, concepts, aligned, fact_index, plan, override_norms):
        # ✅ Task-2: ranked facts（论文口径：terms + tag_priority）
        tags = list(getattr(plan, "focus_tags", []) or [])
        if not tags:
            tags = [c.xml_tag for c in concepts if getattr(c, "xml_tag", None)]
        if not tags:
            tags = ["APPLICATION-SW-COMPONENT-TYPE", "P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"]

        terms = list(getattr(plan, "terms", []) or [])
        tag_priority = getattr(plan, "tag_priority", None)  # planner 可能带
        facts = fact_index.find_by_tags_ranked(
            tags=tags,
            top_k_per_tag=int(getattr(plan, "top_k_facts_per_tag", 4) or 4),
            terms=terms,
            tag_priority=tag_priority,
        )

        # ✅ Task-1: norms（typed + scoped，走你现有 select_and_canonicalize_norms）
        if override_norms is not None:
            norms = override_norms
        else:
            class_tags = [c.xml_tag for c in concepts if getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not class_tags:
                class_tags = [root_type]

            context = {
                "root_type": root_type,
                "focus_tags": tags,
                "terms": terms,
                "fact_xpaths": [f.xpath for f in facts[:20]],
            }

            norms = select_and_canonicalize_norms(
                kg_connector=self.kg,
                class_tags=class_tags,
                query_plan=plan,
                query=question,  # 新增
                config=self._cfg_to_dict()  # 新增
            )
        norm_index = {n.norm_id: n for n in norms}

        # Task-3 generation（原方法：dual-citation）
        answer = self.generator.generate(
            question=question,
            facts=facts,
            norms=norms,
            aligned_concepts=aligned,
        )
        if answer is None:
            raise RuntimeError("LLM generation failed.")

        # Task-4 validation（overall + split）
        report = self.validator.validate(answer, fact_index, norm_index)

        report_f = self.validator.validate(self._trim_answer_keep_only(answer, "facts"), fact_index, norm_index)
        report_n = self.validator.validate(self._trim_answer_keep_only(answer, "norms"), fact_index, norm_index)

        return AuditRunResult(
            system="hybrid",
            answer=answer,
            facts=facts,
            norms=norms,
            validation=report,
            validation_facts=report_f,
            validation_norms=report_n,
            fact_index=fact_index,
            norm_index=norm_index,
        )

    def _run_b1_direct(self, question, root_type, concepts, aligned, fact_index, plan, override_norms):
        """
        B1: Direct context
        - 证据仍可用同样的 retrieval（控制模型容量）
        - 关键差异：generation 不做 facts/norms 显式分区，也不强制 dual-citation
        """
        # reuse hybrid retrieval for facts
        tags = list(getattr(plan, "focus_tags", []) or [])
        if not tags:
            tags = [c.xml_tag for c in concepts if getattr(c, "xml_tag", None)]
        facts = fact_index.find_by_tags_ranked(
            tags=(tags or ["APPLICATION-SW-COMPONENT-TYPE"]),
            top_k_per_tag=int(getattr(plan, "top_k_facts_per_tag", 4) or 4),
            terms=list(getattr(plan, "terms", []) or []),
            tag_priority=getattr(plan, "tag_priority", None),
        )

        if override_norms is not None:
            norms = override_norms
        else:
            class_tags = [c.xml_tag for c in concepts if getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not class_tags:
                class_tags = [root_type]
            norms = select_and_canonicalize_norms(
                self.kg, class_tags, plan,
                query=question,  # 新增
                config=self._cfg_to_dict()  # 新增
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
        )

    def _run_b2_naive_rag(self, question, root_type, concepts, aligned, fact_index, plan, override_norms):
        """
        B2: Naive RAG
        - 把 norms 当做通用 chunk（不typed、不scoped rerank）
        - 与 facts 合并成一个 chunk 池，按词面命中取 topk，再 single-channel 生成
        """
        # candidate facts: 更宽松一点（多取一些再做 naive rank）
        tags = sorted(list(getattr(fact_index, "by_tag", {}).keys()))[:100]
        facts_pool = fact_index.find_by_tags_ranked(
            tags=tags,
            top_k_per_tag=2,  # pool
            terms=list(getattr(plan, "terms", []) or []),
            tag_priority=None,
        )

        # norms pool
        if override_norms is not None:
            norms_pool = override_norms
        else:
            # 最小实现：仍从 linker class + root_type 拉 constraints，但不做 canonicalize rerank
            class_tags = [c.xml_tag for c in concepts if getattr(c, "kind", None) == "Class" and getattr(c, "xml_tag", None)]
            if not class_tags:
                class_tags = [root_type]
            norms_pool = select_and_canonicalize_norms(
                self.kg, class_tags, plan,
                query=question,  # 新增
                config=self._cfg_to_dict()  # 新增
            )

        # 合并成 chunk 池（保持 id，便于映射回 fact_refs/norm_refs）
        chunks = []
        for f in facts_pool:
            chunks.append({"kind": "fact", "id": f.fact_id, "text": f.text, "obj": f})
        for n in norms_pool:
            # 用 raw/requirement 拼一点“通用 chunk 文本”
            txt = (getattr(n, "title", "") or "") + "\n" + (getattr(n, "requirement", "") or "") + "\n" + str(getattr(n, "raw", "") or "")
            chunks.append({"kind": "norm", "id": n.norm_id, "text": txt, "obj": n})

        topk = int(getattr(plan, "topk_norms", 20) or 20) + int(getattr(plan, "top_k_facts_per_tag", 4) or 4) * 5
        picked = self._rank_chunks(chunks, list(getattr(plan, "terms", []) or []), topk=topk)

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
        all_facts = list(getattr(fact_index, "facts", []) or [])
        for f in all_facts:
            cur.execute(
                "INSERT INTO facts (fact_id, tag, xpath, text, xml) VALUES (?,?,?,?,?)",
                (f.fact_id, f.tag, f.xpath, f.text, f.xml),
            )
        conn.commit()

        # 2) LLM -> SQL
        schema_hint = "facts(fact_id TEXT, tag TEXT, xpath TEXT, text TEXT, xml TEXT)"
        sql = self.generator.plan_sql(question=question, schema_hint=schema_hint)
        sql = self._safe_sql(sql)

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

        # 5) generate (NormBank empty -> 走 id-based fallback)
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
        )

    def close(self):
        try:
            self.kg.close()
        except Exception:
            pass


