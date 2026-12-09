"""Minimal client for Venice's OpenAI-compatible chat completions API."""

import os

import requests
from dotenv import load_dotenv

BASE_URL = "https://api.venice.ai/api/v1"
MODEL = "zai-org-glm-5-2"


def chat_completion(prompt: str) -> str:
    """Send a prompt to Venice and return the assistant's response."""
    load_dotenv()
    api_key = os.getenv("VENICE_API_KEY")
    if not api_key:
        raise RuntimeError("VENICE_API_KEY is missing; set it in .env or the environment.")

    response = requests.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise TypeError("Venice response does not contain text content.")
    return content


def main() -> None:
    print(chat_completion("Reply with a brief greeting."))


if __name__ == "__main__":
    main()
