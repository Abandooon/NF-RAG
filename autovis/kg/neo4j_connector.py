from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from neo4j import GraphDatabase
import os
import yaml


@dataclass
class KGClassCandidate:
    xml_tag: Optional[str]
    name: Optional[str]
    description: Optional[str] = None


@dataclass
class KGConstraint:
    # We intentionally keep this generic because the KG already defines its schema.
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
    applies_to_class: Optional[str]  # when APPLIES_TO_CLASS edge exists
    constrains: Optional[str]        # the node it constrains (Class/Attribute IRI)


class MetaModelConnector:
    """Neo4j connector for TBox (Class/Attribute) and K (Constraint) retrieval."""

    def __init__(self, config_path: str = "config/config.yaml"):
        # tolerate different run dirs
        if not os.path.exists(config_path):
            for alt in [os.path.join(".", config_path), os.path.join("..", config_path)]:
                if os.path.exists(alt):
                    config_path = alt
                    break

        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

        neo = cfg.get("neo4j", {}) or {}
        self.database = neo.get("database")

        self.driver = GraphDatabase.driver(
            neo["uri"],
            auth=(neo["user"], neo["password"])
        )

    def close(self):
        self.driver.close()

    # -----------------------------
    # TBox retrieval (existing)
    # -----------------------------
    def get_class_definition(self, class_ident: str) -> Optional[Dict[str, Any]]:
        """Fetch a class definition (with inherited attributes and type info)."""
        query = """
        MATCH (c:Class)
        WHERE c.xml_tag = $id OR c.name = $id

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
            collect({
                iri: coalesce(a.id, elementId(a)),
                name: a.name,
                xml_tag: a.xml_tag,
                xml_wrapper_tag: a.xml_wrapper_tag,
                min_occurs: a.minOccurs,
                max_occurs: a.maxOccurs,
                is_xml_attr: a.isXmlAttr,

                target_type_label: labels(t)[0],
                target_xml_tag: t.xml_tag,
                target_name: t.name,
                target_is_enum: 'Enum' IN labels(t),
                enum_values: enum_vals,

                description: a.description
            }) AS attributes
        """

        with self.driver.session(database=self.database) as session:
            record = session.run(query, id=class_ident).single()
            if not record:
                return None
            data = record.data()
            attrs = data.get("attributes") or []
            data["attributes"] = [a for a in attrs if (a.get("xml_tag") is not None) or (a.get("name") is not None)]
            return data

    # -----------------------------
    # Meta-model search (for linking)
    # -----------------------------
    def search_classes(self, keyword: str, limit: int = 50) -> List[KGClassCandidate]:
        query = """
        MATCH (c:Class)
        WHERE toLower(coalesce(c.xml_tag,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(c.name,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(c.description,'')) CONTAINS toLower($kw)
        RETURN c.xml_tag AS xml_tag, c.name AS name, c.description AS description
        LIMIT $limit
        """
        with self.driver.session(database=self.database) as session:
            rows = session.run(query, kw=keyword, limit=limit).data()
        return [KGClassCandidate(r.get("xml_tag"), r.get("name"), r.get("description")) for r in rows]

    def search_attributes(self, keyword: str, limit: int = 80) -> List[Dict[str, Any]]:
        query = """
        MATCH (a:Attribute)
        WHERE toLower(coalesce(a.xml_tag,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(a.name,'')) CONTAINS toLower($kw)
           OR toLower(coalesce(a.description,'')) CONTAINS toLower($kw)
        RETURN coalesce(a.id, elementId(a)) AS iri, a.xml_tag AS xml_tag, a.name AS name, a.description AS description, a.parentClass AS parentClass
        LIMIT $limit
        """
        with self.driver.session(database=self.database) as session:
            return session.run(query, kw=keyword, limit=limit).data()

    # -----------------------------
    # K retrieval (constraints)
    # -----------------------------
    def get_constraints_for_class(self, class_ident: str, include_inherited: bool = True) -> List[KGConstraint]:
        """Fetch constraints relevant to a class (class-level + attribute-level; optionally through inheritance)."""
        query = """
        MATCH (c:Class)
        WHERE c.xml_tag = $id OR c.name = $id
        WITH c

        // inheritance chain if requested
        OPTIONAL MATCH (c)-[:SUBCLASS_OF*0..]->(sup:Class)
        WITH c, collect(DISTINCT sup) AS supers
        UNWIND supers AS cls

        // class-level constraints
        OPTIONAL MATCH (con1:Constraint)-[:CONSTRAINS]->(cls)

        // attribute-level constraints directly constraining an attribute owned by this (or ancestor) class
        OPTIONAL MATCH (cls)-[:HAS_ATTRIBUTE]->(a:Attribute)<-[:CONSTRAINS]-(con2:Constraint)

        // constraints applied-to-class (for inherited attributes)
        OPTIONAL MATCH (con3:Constraint)-[:APPLIES_TO_CLASS]->(cls)

        WITH collect(DISTINCT con1) + collect(DISTINCT con2) + collect(DISTINCT con3) AS cons, c
        UNWIND cons AS con
        WITH DISTINCT con, c
        WHERE con IS NOT NULL

        // capture edges (best-effort)
        OPTIONAL MATCH (con)-[:APPLIES_TO_CLASS]->(ap_cls:Class)
        OPTIONAL MATCH (con)-[:CONSTRAINS]->(tgt)
        OPTIONAL MATCH (con)-[:IN_SECTION]->(sec)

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
            con.targets AS targets,
            con.references AS references,
            coalesce(sec.id, elementId(sec)) AS section_iri,
            ap_cls.xml_tag AS applies_to_class,
            coalesce(tgt.id, elementId(tgt)) AS constrains
        """
        with self.driver.session(database=self.database) as session:
            rows = session.run(query, id=class_ident).data()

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
                constrains=r.get("constrains")
            ))
        return out

    def get_constraint_by_id(self, norm_id: str) -> Optional[KGConstraint]:
        query = """
        MATCH (con:Constraint)
        WHERE con.id = $id OR elementId(con) = $id
        OPTIONAL MATCH (con)-[:APPLIES_TO_CLASS]->(ap_cls:Class)
        OPTIONAL MATCH (con)-[:CONSTRAINS]->(tgt)
        OPTIONAL MATCH (con)-[:IN_SECTION]->(sec)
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
            con.targets AS targets,
            con.references AS references,
            coalesce(sec.id, elementId(sec)) AS section_iri,
            ap_cls.xml_tag AS applies_to_class,
            coalesce(tgt.id, elementId(tgt)) AS constrains
        LIMIT 1
        """
        with self.driver.session(database=self.database) as session:
            row = session.run(query, id=norm_id).single()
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
            constrains=r.get("constrains")
        )
