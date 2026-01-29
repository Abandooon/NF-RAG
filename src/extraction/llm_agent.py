from openai import OpenAI
import yaml
import json


class LLMExtractor:
    def __init__(self, config_path="config/config.yaml"):
        with open(config_path, 'r', encoding='utf-8') as f:
            self.config = yaml.safe_load(f)

        # 初始化客户端
        self.client = OpenAI(
            api_key=self.config['llm']['api_key'],
            base_url=self.config['llm']['base_url']
        )
        self.model = self.config['llm']['model']

    def extract(self, arxml_content: str, schema_class):
        """
        核心方法：受限神经符号解码
        """
        system_prompt = """
        You are an Expert AUTOSAR Reverse Engineer.
        Your task is to analyze the provided ARXML snippet and extract the structural model.

        CRITICAL RULES:
        1. Strict Schema Compliance: Output must strictly follow the JSON schema.
        2. Semantic Inference: Fill the 'description' field by analyzing the naming conventions (e.g., 'WhlSpd' -> 'Wheel Speed processing').
        3. Extraction: Extract all PORTS and their directions strictly from the XML tags (P-PORT-PROTOTYPE -> Provided, R-PORT-PROTOTYPE -> Required).
        """

        try:
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Analyze this ARXML artifact:\n\n{arxml_content}"},
                ],
                response_format=schema_class,
                temperature=self.config['llm']['temperature'],
            )
            return completion.choices[0].message.parsed

        except Exception as e:
            print(f"LLM Extraction Failed: {e}")
            return None