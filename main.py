import os
import glob
from src.kg.neo4j_connector import MetaModelConnector
from src.extraction.schema_builder import SchemaSynthesizer
from src.extraction.llm_agent import LLMExtractor
from src.visualization.puml_generator import PlantUMLGenerator


def read_arxml(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        return f.read()


def main():
    print(">>> [AutoVis-KGSE] Starting Neuro-Symbolic Reconstruction...")

    # 1. 寻找输入文件
    input_files = glob.glob("data/input_arxml/*.arxml")
    if not input_files:
        print("Error: No ARXML files found in data/input_arxml/")
        return

    target_file = input_files[0]
    print(f"   [Input] Found artifact: {os.path.basename(target_file)}")

    # 2. 连接知识图谱 (Constraint Source)
    print(">>> [Step 1] Connecting to Meta-Model KG...")
    try:
        kg = MetaModelConnector()
        # 假设我们知道这个 ARXML 的根节点类型是 APPLICATION-SW-COMPONENT-TYPE
        # 在实际系统中，这可以通过简单的正则预扫描获得
        root_type = "APPLICATION-SW-COMPONENT-TYPE"
        print(f"   [Query] Fetching constraints for: {root_type}")

        # 3. 动态合成 Schema (Constraint Synthesis)
        print(">>> [Step 2] Synthesizing Dynamic Constraints...")
        synthesizer = SchemaSynthesizer()
        dynamic_schema = synthesizer.synthesize_schema(root_type, kg)
        print(f"   [Schema] Generated Pydantic Model: {dynamic_schema.__name__}")
        print("   [Schema] Constraints Injected: short_name, description, ports(direction, interface)")

        kg.close()

    except Exception as e:
        print(f"   [Error] KG Connection failed: {e}")
        print("   Checking config...")
        return

    # 4. 执行 LLM 提取 (Neuro-Symbolic Decoding)
    print(">>> [Step 3] Executing Constrained Extraction (LLM)...")
    arxml_content = read_arxml(target_file)
    llm = LLMExtractor()

    result_model = llm.extract(arxml_content, dynamic_schema)

    if result_model:
        # 保存 JSON
        json_path = f"data/output_json/{os.path.basename(target_file)}.json"
        with open(json_path, 'w', encoding='utf-8') as f:
            f.write(result_model.model_dump_json(indent=2))
        print(f"   [Output] Structured JSON saved to: {json_path}")

        # 5. 生成可视化
        print(">>> [Step 4] Generating Deterministic Visualization...")
        puml_code = PlantUMLGenerator.generate(result_model)
        puml_path = f"data/output_diagrams/{os.path.basename(target_file)}.puml"
        with open(puml_path, 'w', encoding='utf-8') as f:
            f.write(puml_code)
        print(f"   [Output] PlantUML Code saved to: {puml_path}")

        print("\n=== AI Insight Preview ===")
        print(f"Component: {result_model.short_name}")
        print(f"Summary:   {result_model.description}")
        print("==========================")

    else:
        print("   [Fail] Extraction failed.")


if __name__ == "__main__":
    # 确保目录存在
    os.makedirs("data/output_json", exist_ok=True)
    os.makedirs("data/output_diagrams", exist_ok=True)
    main()