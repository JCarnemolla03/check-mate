import os

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError


class CoachingError(Exception):
    pass


def request_coaching(messages):
    load_dotenv()
    key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    url = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
    if os.getenv("LLM_PROVIDER") != "groq" or url != "https://api.groq.com/openai/v1":
        raise CoachingError("Check LLM_PROVIDER and LLM_BASE_URL against .env.example.")
    if not model or not key or key == "your_groq_api_key":
        raise CoachingError("Configure LLM_API_KEY and LLM_MODEL to enable coaching.")
    try:
        with OpenAI(api_key=key, base_url=url, timeout=30, max_retries=0) as client:
            result = client.chat.completions.create(model=model, messages=messages)
            choice = result.choices[0]
            content = choice.message.content
            if choice.finish_reason == "stop" and isinstance(content, str) and content.strip():
                return model, content.strip()
    except (OpenAIError, ValueError, IndexError, TypeError, AttributeError):
        raise CoachingError("Groq request failed. Check your configuration or try again later.") from None
    raise CoachingError("Groq returned an incomplete response. Try again.")
