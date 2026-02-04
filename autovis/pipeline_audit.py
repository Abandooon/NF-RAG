from __future__ import annotations
from dataclasses import dataclass
from typing import List, Dict, Any, Optional

from autovis.kg.neo4j_connector import MetaModelConnector
from autovis.linking.meta_model_linker import MetaModelLinker, LinkedConcept
from autovis.abox.arxml_index import ARXMLFactIndex, Fact
from autovis.norms.canonicalize import canonicalize, CanonicalNorm
from autovis.generation.claim_generator import ClaimGenerator
from autovis.validation.validator import CitationValidator, ValidationReport
from autovis.generation.models import AnswerBundle


@dataclass
class AuditRunResult:
    answer: AnswerBundle
    facts: List[Fact]
    norms: List[CanonicalNorm]
    validation: ValidationReport


class AuditPipeline:
    """End-to-end: q + ARXML + KG(TBox+K) -> auditable answer."""

    def __init__(self, config_path: str = "config/config.yaml"):
        self.config_path = config_path
        self.kg = MetaModelConnector(config_path=config_path)
        self.linker = MetaModelLinker(self.kg)
        self.generator = ClaimGenerator(config_path=config_path)
        self.validator = CitationValidator(config_path=config_path, support_mode="llm_judge")

    def close(self):
        self.kg.close()

    def run(
        self,
        question: str,
        arxml_path: str,
        root_type: str = "APPLICATION-SW-COMPONENT-TYPE",
        top_k_concepts: int = 5,
        top_k_facts_per_tag: int = 4,
        max_norms: int = 20,
        override_norms: Optional[List[CanonicalNorm]] = None,
    ) -> AuditRunResult:
        # Task-0: linking
        concepts = self.linker.link(question, top_k=top_k_concepts)
        aligned = [c.__dict__ for c in concepts]

        # Task-2: retrieval
        fact_index = ARXMLFactIndex.from_file(arxml_path)
        fact_index.build()

        # choose tags to retrieve facts: use linked xml_tag if it looks like an XML tag, else fallback to common tags
        tags = [c.xml_tag for c in concepts if c.xml_tag]
        tags = [t for t in tags if isinstance(t, str) and len(t) >= 3]
        if not tags:
            tags = ["APPLICATION-SW-COMPONENT-TYPE", "P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE", "SHORT-NAME"]

        facts = fact_index.find_by_tags(tags, top_k_per_tag=top_k_facts_per_tag)

        norms: List[CanonicalNorm] = []
        if override_norms is not None:
            norms = override_norms
        else:
            # retrieve constraints from KG for best class concept, else root_type
            class_key = None
            for c in concepts:
                if c.kind == "Class" and c.xml_tag:
                    class_key = c.xml_tag
                    break
            class_key = class_key or root_type
            cons = self.kg.get_constraints_for_class(class_key, include_inherited=True)
            norms = [canonicalize(x) for x in cons][:max_norms]

        norm_index = {n.norm_id: n for n in norms}

        # Task-3: generation
        answer = self.generator.generate(
            question=question,
            facts=facts,
            norms=norms,
            aligned_concepts=aligned,
        )
        if answer is None:
            raise RuntimeError("LLM generation failed.")

        # Task-4: validation
        report = self.validator.validate(answer, fact_index, norm_index)

        return AuditRunResult(
            answer=answer,
            facts=facts,
            norms=norms,
            validation=report
        )
