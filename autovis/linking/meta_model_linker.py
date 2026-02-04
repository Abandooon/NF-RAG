from __future__ import annotations
from dataclasses import dataclass
from typing import List, Tuple, Optional, Dict, Any
import re
from autovis.kg.neo4j_connector import MetaModelConnector, KGClassCandidate


@dataclass
class LinkedConcept:
    kind: str  # "Class" | "Attribute"
    xml_tag: Optional[str]
    name: Optional[str]
    score: float
    evidence: str  # why we think so (lexical hit)


def _tokenize(q: str) -> List[str]:
    # Keep AUTOSAR-like tokens and natural tokens
    q2 = q.replace("-", " ").replace("/", " ")
    # include UPPERCASE tokens, camelcase pieces, and chinese words (best-effort)
    raw = re.findall(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", q2)
    # normalize
    return [t.strip() for t in raw if t.strip()]

def _score_hit(text: str, token: str) -> float:
    if not text:
        return 0.0
    t = token.lower()
    s = text.lower()
    if t == s:
        return 3.0
    if t in s:
        # longer token -> stronger
        return 1.0 + min(1.0, len(t) / 10.0)
    return 0.0


class MetaModelLinker:
    """Task-0: map question mentions -> TBox concepts (classes/attributes).

    Two-stage in paper: bi-encoder recall + cross-encoder rerank.
    Here we implement a deterministic "good enough" baseline (lexical retrieval + scoring),
    and leave a plug-in point for LLM rerank if you want to swap later.
    """

    def __init__(self, kg: MetaModelConnector):
        self.kg = kg

    def link(self, question: str, top_k: int = 5) -> List[LinkedConcept]:
        tokens = _tokenize(question)
        if not tokens:
            return []

        # recall: query KG with the most informative tokens first
        tokens_sorted = sorted(tokens, key=len, reverse=True)[:6]

        class_cands: Dict[str, LinkedConcept] = {}
        attr_cands: Dict[str, LinkedConcept] = {}

        for tok in tokens_sorted:
            for c in self.kg.search_classes(tok, limit=40):
                key = c.xml_tag or c.name or ""
                if not key:
                    continue
                score = _score_hit(c.xml_tag or "", tok) + _score_hit(c.name or "", tok) + 0.5 * _score_hit(c.description or "", tok)
                ev = f"hit({tok}) in [{c.xml_tag or c.name}]"
                prev = class_cands.get(key)
                if prev is None or score > prev.score:
                    class_cands[key] = LinkedConcept(kind="Class", xml_tag=c.xml_tag, name=c.name, score=score, evidence=ev)

            for a in self.kg.search_attributes(tok, limit=60):
                key = a.get("iri") or (a.get("xml_tag") or a.get("name") or "")
                if not key:
                    continue
                score = _score_hit(a.get("xml_tag") or "", tok) + _score_hit(a.get("name") or "", tok) + 0.5 * _score_hit(a.get("description") or "", tok)
                ev = f"hit({tok}) in [{a.get('xml_tag') or a.get('name')}] parent={a.get('parentClass')}"
                prev = attr_cands.get(key)
                if prev is None or score > prev.score:
                    attr_cands[key] = LinkedConcept(kind="Attribute", xml_tag=a.get("xml_tag"), name=a.get("name"), score=score, evidence=ev)

        merged = list(class_cands.values()) + list(attr_cands.values())
        merged.sort(key=lambda x: x.score, reverse=True)
        return merged[:top_k]
