import json
import time
import re
import os
import yaml
from typing import Dict, Any, Optional, Type
from openai import OpenAI
from pydantic import BaseModel


class LLMExtractor:
    def __init__(self, config_path="config/config.yaml"):
        # 1. 加载配置
        self.config = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                self.config = yaml.safe_load(f)

        # 2. 获取 API Key (优先环境变量)
        api_key = os.getenv("LLM_API_KEY") or self.config.get('llm', {}).get('api_key')
        if not api_key:
            # 仅做提示，不阻断初始化
            print("[Warning] API Key not found in env (LLM_API_KEY) or config.")

        # 3. 处理 Base URL
        base_url = self.config.get('llm', {}).get('base_url', "https://api.openai.com/v1")
        base_url = self._normalize_base_url(base_url)

        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url
        )
        self.model = self.config.get('llm', {}).get('model', "gpt-4o")
        self.temperature = self.config.get('llm', {}).get('temperature', 0.1)
        self.max_retries = 3
        self.rate_limit_sleep = 1.0

    def extract(self, arxml_content: str, schema_class: Type[BaseModel]) -> Optional[BaseModel]:
        """
        核心方法：多策略神经符号解码
        """
        system_prompt = """
        You are an Expert AUTOSAR Reverse Engineer.
        Analyze the provided ARXML snippet and extract the structural model.

        CRITICAL RULES:
        1. Output ONLY JSON.
        2. Strict Schema Compliance: The output must match the structure defined.
        3. Extract all PORTS (P-PORT/R-PORT) and their directions.
        4. Infer 'description' fields based on naming (e.g., 'WhlSpd' -> 'Wheel Speed').
        """

        user_prompt = f"Analyze this ARXML artifact:\n\n{arxml_content}"

        # 策略 1: Beta Parse (Structured Outputs)
        # 这是最理想的路径，利用 OpenAI SDK 的自动解析
        try:
            # print(">>> [LLM] Trying Structured Outputs (Strict Mode)...")
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format=schema_class,
                temperature=self.temperature,
            )
            # print("   [Success] Strict Mode passed.")
            return completion.choices[0].message.parsed

        except Exception as e:
            print(f"   [Warn] Structured Outputs failed: {e}. Falling back to JSON Mode...")

        # 准备 JSON Schema 用于后续提示
        json_schema = schema_class.model_json_schema()

        # 策略 2: JSON Mode (response_format={"type": "json_object"})
        # 适用于不支持 Strict Mode 的模型/代理，或者 Schema过于复杂导致 Strict 校验失败的情况
        for attempt in range(self.max_retries):
            try:
                # 增强提示，手动注入 Schema 要求
                fallback_system_prompt = system_prompt + f"\n\nOutput strictly follows this JSON Schema:\n{json.dumps(json_schema, indent=2)}"

                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": fallback_system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=self.temperature,
                    seed=42
                )

                text = resp.choices[0].message.content or ""

                # 尝试解析
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    # 策略 3: 文本修复 (Text Repair)
                    # 解决常见的 Markdown 代码块包裹、转义字符错误等问题
                    print(f"   [Warn] JSON Decode failed, attempting repair (Attempt {attempt + 1})...")
                    data = self._repair_and_parse_json(text)

                # 验证并转换为 Pydantic 对象
                return schema_class.model_validate(data)

            except Exception as e:
                print(f"   [Error] JSON Mode attempt {attempt + 1} failed: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.rate_limit_sleep)
                else:
                    print("   [Fail] All extraction strategies exhausted.")
                    return None

        return None

    def _normalize_base_url(self, url: str) -> str:
        """规范化 Base URL，确保以 /v1 结尾（如果是 OpenAI 兼容接口）"""
        if not url:
            return "https://api.openai.com/v1"
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if not url.rstrip("/").endswith("/v1") and "azure" not in url:
            url = url.rstrip("/") + "/v1"
        return url

    def _repair_and_parse_json(self, text: str) -> Dict[str, Any]:
        """
        鲁棒性修复：提取 markdown 中的 json，处理未闭合引号等常见 LLM 格式错误
        """
        # 1. 移除 Markdown 代码块标记
        text = re.sub(r"```json\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"```\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)

        # 2. 尝试直接解析
        try:
            return json.loads(text)
        except:
            pass

        # 3. 截取最外层 {}
        if "{" in text and "}" in text:
            text = text[text.find("{"): text.rfind("}") + 1]

        # 4. 替换中文引号
        text = text.replace("“", '"').replace("”", '"')

        # 5. 简单的尾随逗号处理 (Regex)
        text = re.sub(r",(\s*[}\]])", r"\1", text)

        return json.loads(text)