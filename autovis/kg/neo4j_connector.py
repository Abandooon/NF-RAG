from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from neo4j import GraphDatabase
import os
import re
import yaml


@dataclass
class KGClassCandidate:
    element_id: str
    iri: Optional[str]
    xml_tag: Optional[str]
    name: Optional[str]
    description: Optional[str] = None


@dataclass
class KGConstraint:
    norm_id: str
    cid: Optional[str]
    title: Optional[str]
    constraint_type: Optional[str]
    id_type: Optional[str]
    is_active: Optional[bool]
    expression: Optional[str]
    value: Optional[Any]
    scope_path: Optional[List[str]]
    targets: Optional[Any]
    references: Optional[List[str]]
    section_iri: Optional[str]
    applies_to_class: Optional[str]
    constrains: Optional[str]
    hop_distance: int = 0  # ← 新增：继承链跳数，0=直接约束


def _xml_tag_to_camel(tag: str) -> str:
    tag = (tag or "").strip()
    if not tag:
        return ""
    parts = re.split(r"[-_\s]+", tag)
    parts = [p for p in parts if p]
    out: List[str] = []
    for p in parts:
        if p.isdigit():
            out.append(p)
        else:
            out.append(p[:1].upper() + p[1:].lower())
    return "".join(out)


def _expand_class_idents(ident: str) -> List[str]:
    ident = (ident or "").strip()
    if not ident:
        return []
    cands = [ident]
    if "-" in ident or "_" in ident or ident.upper() == ident:
        camel = _xml_tag_to_camel(ident)
        if camel:
            cands.append(camel)
    seen = set()
    out = []
    for x in cands:
        if x not in seen:
            out.append(x)
            seen.add(x)
    return out


def _parse_autosar_version_from_iri(iri: Optional[str]) -> Tuple[int, int, int]:
    if not iri:
        return (-1, -1, -1)
    m = re.search(r":(\d+)[-_.](\d+)[-_.](\d+)/", iri)
    if not m:
        return (-1, -1, -1)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


class MetaModelConnector:
    """Neo4j connector for TBox (Class/Attribute) + K (Constraints)."""

    def __init__(self, config_path: str = "config/config.yaml"):
        from pathlib import Path

        possible_paths = [
            config_path,
            os.path.join(os.getcwd(), config_path),
            os.path.join(os.path.dirname(__file__), "..", "..", config_path),
            os.path.join(Path(__file__).parent.parent.parent, config_path),
        ]
        actual_path = None
        for p in possible_paths:
            if os.path.exists(p):
                actual_path = p
                break
        if actual_path is None:
            raise FileNotFoundError(
                "Config file not found. Tried:\n" + "\n".join(f"  - {p}" for p in possible_paths)
            )

        with open(actual_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

        neo = cfg.get("neo4j", {}) or {}
        self.database = neo.get("database")
        self.driver = GraphDatabase.driver(neo["uri"], auth=(neo["user"], neo["password"]))

    def get_constraints_with_distance(
            self,
            class_tags: List[str],
            max_hops: int = 3,
            constraint_types: Optional[List[str]] = None
    ) -> List[Tuple[Dict[str, Any], int]]:
        """
        获取约束及其距离信息（含 applies_to_class / targets 用于后续过滤）

        Args:
            class_tags: 类标签列表
            max_hops: 最大继承跳数
            constraint_types: 可选的约束类型过滤

        Returns:
            List[(constraint_dict, distance), ...]
            constraint_dict 包含原有字段 + applies_to_class / targets_json / value / cid
            distance: 0=自身, 1=父类, 2=祖父类, ...
        """
        if not class_tags:
            return []

        query = f"""
        MATCH (target:Class)
        WHERE target.xml_tag IN $tags

        MATCH path = (target)-[:SUBCLASS_OF*0..{max_hops}]->(ancestor)
        MATCH (norm:Constraint)-[:CONSTRAINS]->(ancestor)

        WHERE ($types IS NULL OR norm.constraint_type IN $types)

        // ---- 新增：获取 applies_to_class ----
        OPTIONAL MATCH (norm)-[:APPLIES_TO_CLASS]->(ap_cls:Class)

        WITH norm, min(length(path)) AS dist, ap_cls
        ORDER BY dist ASC, norm.constraint_type

        RETURN DISTINCT
            norm.id AS id,
            norm.cid AS cid,
            norm.constraint_type AS constraint_type,
            norm.expression AS expression,
            norm.description AS description,
            norm.scope_path AS scope_path,
            norm.id_type AS id_type,
            norm.value AS value,
            norm.targets_json AS targets_json,
            norm.references AS references,
            ap_cls.xml_tag AS applies_to_class,
            dist
        """

        with self.driver.session(database=self.database) as session:
            result = session.run(
                query,
                tags=class_tags,
                types=constraint_types
            )

            constraints_with_dist = []
            seen_ids = set()
            for record in result:
                nid = record['id']
                # 同一约束可能因多条继承路径出现多次，保留距离最短的
                if nid in seen_ids:
                    continue
                seen_ids.add(nid)

                constraint_dict = {
                    'id': nid,
                    'cid': record['cid'],
                    'constraint_type': record['constraint_type'],
                    'expression': record['expression'],
                    'description': record['description'],
                    'scope': record['scope_path'],
                    'id_type': record['id_type'],
                    'value': record['value'],
                    'targets_json': record['targets_json'],
                    'references': record['references'],
                    'applies_to_class': record['applies_to_class'],
                }
                distance = record['dist']
                constraints_with_dist.append((constraint_dict, distance))

            return constraints_with_dist

    def close(self):
        self.driver.close()

    def _session(self):
        if self.database:
            return self.driver.session(database=self.database)
        return self.driver.session()

    def _make_ident_params(self, ident: str) -> Dict[str, Any]:
        cands = _expand_class_idents(ident)
        return {
            "cands_upper": [x.upper() for x in cands],
            "cands_lower": [x.lower() for x in cands],
            "cands_raw": cands,
            "ident_upper": (ident or "").strip().upper(),
            "ident_lower": (ident or "").strip().lower(),
        }

    def probe(self, sample_n: int = 5) -> Dict[str, Any]:
        out: Dict[str, Any] = {"database": self.database}
        with self._session() as session:
            try:
                out["db_name"] = session.run("RETURN db.name() AS n").single()["n"]
            except Exception:
                out["db_name"] = None

            out["n_class"] = session.run("MATCH (c:Class) RETURN count(c) AS n").single()["n"]
            out["n_attr"] = session.run("MATCH (a:Attribute) RETURN count(a) AS n").single()["n"]
            out["n_constraint"] = session.run("MATCH (con:Constraint) RETURN count(con) AS n").single()["n"]

            samples = session.run(
                """
                MATCH (c:Class)
                RETURN elementId(c) AS eid, c.id AS iri, c.xml_tag AS xml_tag, c.name AS name
                LIMIT $k
                """,
                k=sample_n
            ).data()
            out["class_samples"] = samples
        return out

    def _resolve_best_class(self, class_ident: str) -> Optional[KGClassCandidate]:
        params = self._make_ident_params(class_ident)
        q = """
        MATCH (c:Class)
        WHERE (toUpper(coalesce(c.xml_tag,'')) IN $cands_upper)
           OR (toLower(coalesce(c.name,''))   IN $cands_lower)
           OR (coalesce(c.id,'')              IN $cands_raw)
           OR (elementId(c)                   IN $cands_raw)
        RETURN elementId(c) AS eid, c.id AS iri, c.xml_tag AS xml_tag, c.name AS name, c.description AS description
        """
        with self._session() as session:
            rows = session.run(q, **params).data()

        if not rows:
            return None

        ident_upper = params["ident_upper"]
        ident_lower = params["ident_lower"]

        def score(r: Dict[str, Any]) -> Tuple[int, Tuple[int, int, int]]:
            s = 0
            xml_tag = (r.get("xml_tag") or "").upper()
            name = (r.get("name") or "").lower()
            if xml_tag and xml_tag == ident_upper:
                s += 100
            if name and name == ident_lower:
                s += 90
            if xml_tag and ident_upper and ident_upper in xml_tag:
                s += 10
            if name and ident_lower and ident_lower in name:
                s += 8
            ver = _parse_autosar_version_from_iri(r.get("iri"))
            return (s, ver)

        best = max(rows, key=score)
        return KGClassCandidate(
            element_id=best["eid"],
            iri=best.get("iri"),
            xml_tag=best.get("xml_tag"),
            name=best.get("name"),
            description=best.get("description"),
        )

    # -----------------------------
    # TBox retrieval
    # -----------------------------
    def get_class_definition(self, class_ident: str) -> Optional[Dict[str, Any]]:
        cand = self._resolve_best_class(class_ident)
        if not cand:
            return None

        query = """
        MATCH (c:Class)
        WHERE elementId(c) = $eid

        OPTIONAL MATCH (c)-[:SUBCLASS_OF*0..]->(p:Class)
        WITH c, collect(DISTINCT p) AS ancestors
        UNWIND ancestors AS cls

        OPTIONAL MATCH (cls)-[:HAS_ATTRIBUTE]->(a:Attribute)
        OPTIONAL MATCH (a)-[:TYPE_OF]->(t)
        OPTIONAL MATCH (t:Enum)-[:HAS_LITERAL]->(ev:EnumLiteral)

        WITH c, a, t, collect(DISTINCT ev.value) AS enum_vals
        RETURN
            c.name AS class_name,
            c.xml_tag AS class_tag,
            coalesce(c.id, elementId(c)) AS class_iri,
            c.description AS class_description,
            collect({
                iri: coalesce(a.id, elementId(a)),
                name: a.name,
                xml_tag: a.xml_tag,
                xml_wrapper_tag: a.xml_wrapper_tag,
                min_occurs: a.minOccurs,
                max_occurs: a.maxOccurs,
                is_xml_attr: a.isXmlAttr,

                target_type_label: CASE WHEN t IS NULL THEN NULL ELSE labels(t)[0] END,
                target_xml_tag: t.xml_tag,
                target_name: t.name,
                target_is_enum: CASE WHEN t IS NULL THEN false ELSE ('Enum' IN labels(t)) END,
                enum_values: enum_vals,

                description: a.description
            }) AS attributes
        """

        with self._session() as session:
            record = session.run(query, eid=cand.element_id).single()
            if not record:
                return None
            data = record.data()
            attrs = data.get("attributes") or []
            data["attributes"] = [a for a in attrs if (a.get("xml_tag") is not None) or (a.get("name") is not None)]
            return data

    def search_classes(self, keyword: str, limit: int = 50) -> List[KGClassCandidate]:
        q = """
        MATCH (c:Class)
        WHERE toLower(coalesce(c.xml_tag,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(c.name,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(c.description,'')) CONTAINS toLower($kw)
        RETURN elementId(c) AS eid, c.id AS iri, c.xml_tag AS xml_tag, c.name AS name, c.description AS description
        LIMIT $limit
        """
        with self._session() as session:
            rows = session.run(q, kw=keyword, limit=limit).data()
        return [
            KGClassCandidate(r["eid"], r.get("iri"), r.get("xml_tag"), r.get("name"), r.get("description"))
            for r in rows
        ]

    def search_attributes(self, keyword: str, limit: int = 80) -> List[Dict[str, Any]]:
        q = """
        MATCH (a:Attribute)
        WHERE toLower(coalesce(a.xml_tag,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(a.name,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(a.description,'')) CONTAINS toLower($kw)
        RETURN
            coalesce(a.id, elementId(a)) AS iri,
            a.xml_tag AS xml_tag,
            a.name AS name,
            a.description AS description,
            a.parentClass AS parentClass
        LIMIT $limit
        """
        with self._session() as session:
            return session.run(q, kw=keyword, limit=limit).data()

    # -----------------------------
    # Helpers for prioritization
    # -----------------------------
    def get_attribute_by_xml_tag(self, xml_tag: str) -> Optional[Dict[str, Any]]:
        """Exact lookup for an Attribute by xml_tag/name/id; returns description if present."""
        ident = (xml_tag or "").strip()
        if not ident:
            return None
        q = """
        MATCH (a:Attribute)
        WHERE toUpper(coalesce(a.xml_tag,'')) = toUpper($ident)
           OR toLower(coalesce(a.name,''))   = toLower($ident)
           OR coalesce(a.id,'')              = $ident
           OR elementId(a)                   = $ident
        RETURN
            coalesce(a.id, elementId(a)) AS iri,
            a.xml_tag AS xml_tag,
            a.name AS name,
            a.description AS description,
            a.parentClass AS parentClass
        LIMIT 1
        """
        with self._session() as session:
            row = session.run(q, ident=ident).single()
        return row.data() if row else None

    def has_definition_constraints(self, class_ident: str, include_inherited: bool = True) -> bool:
        """Fast check: does this class (or its inherited chain) have any 'definition' constraints?"""
        cons = self.get_constraints_for_class(class_ident, include_inherited=include_inherited)
        for c in cons:
            if (c.constraint_type or "").lower() == "definition":
                return True
        return False

        # 替换整个 get_constraints_for_class 方法

    def get_constraints_for_class(self, class_ident: str, include_inherited: bool = True) -> List[KGConstraint]:
        """
        v4: Cypher 保持与原始版本几乎一致（已验证可工作），
        唯一改动：SUBCLASS_OF 深度从无限改为 *0..4
        hop_distance 在 Python 侧估算。
        """
        cand = self._resolve_best_class(class_ident)
        if not cand:
            return []
        # ✅ 与原始 Cypher 结构一致，仅限制继承深度
        q = """
        MATCH (c:Class) WHERE elementId(c) = $eid
        OPTIONAL MATCH (c)-[:SUBCLASS_OF*0..4]->(sup:Class)
        WITH c, collect(DISTINCT sup) AS supers
        WITH CASE WHEN $include_inherited THEN supers ELSE [c] END AS classes
        UNWIND classes AS cls
        OPTIONAL MATCH (con1:Constraint)-[:CONSTRAINS]->(cls)
        OPTIONAL MATCH (con2:Constraint)-[:APPLIES_TO_CLASS]->(cls)
        OPTIONAL MATCH (cls)-[:HAS_ATTRIBUTE]->(a:Attribute)<-[:CONSTRAINS]-(con3:Constraint)
        WITH collect(DISTINCT con1) + collect(DISTINCT con2) + collect(DISTINCT con3) AS cons
        UNWIND cons AS con
        WITH DISTINCT con
        WHERE con IS NOT NULL
        OPTIONAL MATCH (con)-[:APPLIES_TO_CLASS]->(ap_cls:Class)
        OPTIONAL MATCH (con)-[:CONSTRAINS]->(tgt)
        WITH con, ap_cls, collect(DISTINCT coalesce(tgt.id, elementId(tgt))) AS tgts
        RETURN
            coalesce(con.id, elementId(con)) AS norm_id,
            con.cid AS cid,
            con.title AS title,
            con.constraint_type AS constraint_type,
            con.id_type AS id_type,
            con.is_active AS is_active,
            con.expression AS expression,
            con.value AS value,
            con.scope_path AS scope_path,
            con.targets_json AS targets,
            con.references AS references,
            NULL AS section_iri,
            ap_cls.xml_tag AS applies_to_class,
            head(tgts) AS constrains
        """
        with self._session() as session:
            rows = session.run(q, eid=cand.element_id, include_inherited=include_inherited).data()
        out: List[KGConstraint] = []
        for r in rows:
            out.append(KGConstraint(
                norm_id=r.get("norm_id"),
                cid=r.get("cid"),
                title=r.get("title"),
                constraint_type=r.get("constraint_type"),
                id_type=r.get("id_type"),
                is_active=r.get("is_active"),
                expression=r.get("expression"),
                value=r.get("value"),
                scope_path=r.get("scope_path"),
                targets=r.get("targets"),
                references=r.get("references"),
                section_iri=r.get("section_iri"),
                applies_to_class=r.get("applies_to_class"),
                constrains=r.get("constrains"),
                hop_distance=0,  # Python 侧估算，见下方
            ))
        return out

    def get_all_constraints(self, limit: int = 5000) -> List[KGConstraint]:
        """
        Baseline/B2 用：拉取全量 Constraint（不做 class scope 过滤）。
        注意：limit 仅用于避免一次性拉太大，可在 config.yaml 里配 run.b2_norm_pool_limit。
        """
        q = """
        MATCH (con:Constraint)
        OPTIONAL MATCH (con)-[:APPLIES_TO_CLASS]->(ap_cls:Class)
        OPTIONAL MATCH (con)-[:CONSTRAINS]->(tgt)
        WITH con, ap_cls, collect(DISTINCT coalesce(tgt.id, elementId(tgt))) AS tgts
        RETURN
            coalesce(con.id, elementId(con)) AS norm_id,
            con.cid AS cid,
            con.title AS title,
            con.constraint_type AS constraint_type,
            con.id_type AS id_type,
            con.is_active AS is_active,
            con.expression AS expression,
            con.value AS value,
            con.scope_path AS scope_path,
            con.targets_json AS targets,
            con.references AS references,
            NULL AS section_iri,
            ap_cls.xml_tag AS applies_to_class,
            head(tgts) AS constrains
        LIMIT $limit
        """
        with self._session() as session:
            rows = session.run(q, limit=int(limit)).data()
        out: List[KGConstraint] = []
        for r in rows:
            out.append(KGConstraint(
                norm_id=r.get("norm_id"),
                cid=r.get("cid"),
                title=r.get("title"),
                constraint_type=r.get("constraint_type"),
                id_type=r.get("id_type"),
                is_active=r.get("is_active"),
                expression=r.get("expression"),
                value=r.get("value"),
                scope_path=r.get("scope_path"),
                targets=r.get("targets"),
                references=r.get("references"),
                section_iri=r.get("section_iri"),
                applies_to_class=r.get("applies_to_class"),
                constrains=r.get("constrains"),
                hop_distance=0,
            ))
        return out

    def get_constraint_by_id(self, norm_id: str) -> Optional[KGConstraint]:
        """
        单条约束查询：不使用 IN_SECTION；targets 兼容 targets_json。
        """
        q = """
        MATCH (con:Constraint)
        WHERE con.id = $id OR elementId(con) = $id
        OPTIONAL MATCH (con)-[:APPLIES_TO_CLASS]->(ap_cls:Class)
        OPTIONAL MATCH (con)-[:CONSTRAINS]->(tgt)
        WITH con, ap_cls, collect(DISTINCT coalesce(tgt.id, elementId(tgt))) AS tgts
        RETURN
            coalesce(con.id, elementId(con)) AS norm_id,
            con.cid AS cid,
            con.title AS title,
            con.constraint_type AS constraint_type,
            con.id_type AS id_type,
            con.is_active AS is_active,
            con.expression AS expression,
            con.value AS value,
            con.scope_path AS scope_path,
            con.targets_json AS targets,
            con.references AS references,
            NULL AS section_iri,
            ap_cls.xml_tag AS applies_to_class,
            head(tgts) AS constrains
        LIMIT 1
        """
        with self._session() as session:
            row = session.run(q, id=norm_id).single()
        if not row:
            return None
        r = row.data()
        return KGConstraint(
            norm_id=r.get("norm_id"),
            cid=r.get("cid"),
            title=r.get("title"),
            constraint_type=r.get("constraint_type"),
            id_type=r.get("id_type"),
            is_active=r.get("is_active"),
            expression=r.get("expression"),
            value=r.get("value"),
            scope_path=r.get("scope_path"),
            targets=r.get("targets"),
            references=r.get("references"),
            section_iri=r.get("section_iri"),
            applies_to_class=r.get("applies_to_class"),
            constrains=r.get("constrains"),
        )