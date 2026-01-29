from neo4j import GraphDatabase
import yaml
import os


class MetaModelConnector:
    def __init__(self, config_path="config/config.yaml"):
        # 加载配置
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                self.config = yaml.safe_load(f)
        else:
            raise FileNotFoundError(f"Config file not found at {config_path}")

        self.driver = GraphDatabase.driver(
            self.config['neo4j']['uri'],
            auth=(self.config['neo4j']['user'], self.config['neo4j']['password'])
        )

    def close(self):
        self.driver.close()

    def get_class_definition(self, xml_tag_name: str):
        """
        获取某个 Class (根据 xml_tag) 的所有属性定义。
        逻辑参考 query_note.md Section 3: 连同父类继承的属性一并列出。
        """
        query = """
        MATCH (c:Class {xml_tag: $tag})-[:SUBCLASS_OF*0..]->(sup:Class)
        MATCH (sup)-[:HAS_ATTRIBUTE]->(a:Attribute)
        OPTIONAL MATCH (a)-[:TYPE_OF]->(t)
        RETURN 
            a.name                    AS attr_name,
            a.xml_tag                 AS attr_xml_tag,
            a.minOccurs               AS min_occurs,
            a.maxOccurs               AS max_occurs,
            a.description             AS description,
            labels(t)[0]              AS target_type_label, -- Class / Enum / Primitive
            t.xml_tag                 AS target_xml_tag,    -- 如果是 Class
            t.name                    AS target_name        -- 如果是 Enum 或其他
        ORDER BY attr_xml_tag
        """

        definition = {
            "xml_tag": xml_tag_name,
            "properties": [],
            "relations": []
        }

        with self.driver.session() as session:
            result = session.run(query, tag=xml_tag_name)
            for record in result:
                attr = {
                    "name": record["attr_name"],
                    "xml_tag": record["attr_xml_tag"],
                    "min_occurs": int(record["min_occurs"] or 0),
                    "max_occurs": record["max_occurs"],  # 可能是 "unbounded"
                    "target_type": record["target_type_label"],  # Class, Enum, etc.
                    "target_xml_tag": record["target_xml_tag"],
                    "target_name": record["target_name"],
                    "description": record["description"]
                }

                # 区分是普通属性还是对象引用/包含关系
                if record["target_type_label"] == "Class":
                    definition["relations"].append(attr)
                else:
                    definition["properties"].append(attr)

        return definition