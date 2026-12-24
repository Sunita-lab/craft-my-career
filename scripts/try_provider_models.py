"""Try a few backup models with the same tiny JSON question and show which ones work (to choose GROQ_MODEL / NVIDIA_MODEL).

Run from the project root:  python -m scripts.try_provider_models
It makes about 6 small requests (3 seconds apart) with your keys. Keys are never printed.
Pass your own model ids as 'provider:model' arguments to test others, for example:
    python -m scripts.try_provider_models nvidia:z-ai/glm-5.3-flash
"""
import json
import sys
import time

import src.llm as llm

DEFAULT_CANDIDATES = [
    ("groq", "openai/gpt-oss-120b"),
    ("nvidia", "z-ai/glm-5.3-flash"),
    ("nvidia", "qwen/qwen4-35b-a3b"),
    ("nvidia", "minimaxai/minimax-m3.1-flash"),
    ("nvidia", "google/gemma-3-12b-it"),
    ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b"),
]
PROMPT = ('Return a JSON object with two keys: "name" (a short fictional first name) and '
          '"skills" (a list of exactly 3 programming skills of a student who knows Python).')


def main() -> None:
    candidates = [tuple(arg.split(":", 1)) for arg in sys.argv[1:]] or DEFAULT_CANDIDATES
    for provider, model in candidates:
        started = time.time()
        try:
            text = llm._generate_compatible(provider, model, PROMPT, None, True, 0.0)
            seconds = time.time() - started
            try:
                data = json.loads(text)
                valid = isinstance(data.get("name"), str) and isinstance(data.get("skills"), list) \
                    and len(data["skills"]) == 3
                verdict = "JSON OK" if valid else "JSON parsed but the shape is wrong"
            except (ValueError, AttributeError):
                verdict = "answered, but not valid JSON: " + (text or "")[:60].replace("\n", " ")
            print(f"{provider}:{model} | {seconds:.1f} s | {verdict}")
        except llm.ProviderError as e:
            print(f"{provider}:{model} | failed ({e.category}): {str(e)[:90]}")
        time.sleep(3)


main()