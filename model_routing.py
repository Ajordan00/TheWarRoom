"""
model_routing.py — Dual-Provider Load Balancing & Cross-Fallback

DISTRIBUTION STRATEGY:
- Groq (Llama 3 8B/70B): High speed, high rate limit. Handles technical, risk, macro, and fundamental analysis.
- Google AI (Gemini 2.5): Excellent context synthesis and adversarial reasoning. Handles the Bear and the Boss.
- OpenRouter: COMPLETELY REMOVED.
"""

def get_model_for_agent(agent_name: str) -> dict:
    """
    Returns the routing configuration dict for a given agent.
    Expected by call_llm: {"provider": str, "model": str}
    """
    
    # ── GROQ ─────────────────────────────────────────────────────────
    if agent_name == "Technician":
        return {"provider": "groq", "model": "llama-3.1-8b-instant"}
        
    elif agent_name == "Risk":
        return {"provider": "groq", "model": "llama-3.1-8b-instant"}
        
    elif agent_name == "BullRebuttal":
        return {"provider": "groq", "model": "llama-3.1-8b-instant"}

    elif agent_name == "Macro":
        return {"provider": "groq", "model": "llama-3.3-70b-versatile"}
        
    elif agent_name == "Fundamentalist":
        return {"provider": "groq", "model": "llama-3.3-70b-versatile"}


    # ── GOOGLE AI / GEMINI ───────────────────────────────────────────
    elif agent_name == "Bear":
        return {"provider": "gemini", "model": "gemini-2.5-flash"}
        
    elif agent_name == "Boss":
        # We use Flash here to ensure we don't hit the strict 2 RPM limit of Gemini Pro
        return {"provider": "gemini", "model": "gemini-2.5-flash"}


    # ── FALLBACK ─────────────────────────────────────────────────────
    return {"provider": "groq", "model": "llama-3.1-8b-instant"}