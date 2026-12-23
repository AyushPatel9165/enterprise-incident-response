"""Check the three API keys against the real services, without printing them.

Run from the project folder: python -m app.check_keys
"""
from pinecone import Pinecone

from app import config, services


def check_gemini() -> str:
    services.embed_query("ping")
    services.generate_text("Reply with OK.", "ping")
    return f"{config.GEMINI_MODEL} and {config.EMBEDDING_MODEL} answered"


def check_pinecone() -> str:
    found = Pinecone(api_key=config.PINECONE_API_KEY).has_index(config.PINECONE_INDEX)
    return f"connected; index '{config.PINECONE_INDEX}' " + ("exists" if found else "is created on first use")


def check_tavily() -> str:
    services.web_search("ping")  # uses 1 of the monthly search credits
    return "search answered"


def main() -> int:
    checks = {"GEMINI_API_KEY": check_gemini, "PINECONE_API_KEY": check_pinecone, "TAVILY_API_KEY": check_tavily}
    failed = 0
    for name, check in checks.items():
        key = getattr(config, name)
        if not key:
            print(f"FAIL  {name}: not set in .env")
            failed += 1
            continue
        try:
            print(f"OK    {name}: {check()}")
        except Exception as error:
            # The length shows a half-copied key without showing the key itself.
            detail = str(error).replace(key, "***")[:200]
            print(f"FAIL  {name} ({len(key)} characters): {type(error).__name__}: {detail}")
            failed += 1
    print("Fix the lines marked FAIL in .env, then run this again." if failed else "All keys work.")
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
