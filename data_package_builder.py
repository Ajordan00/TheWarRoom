"""
data_package_builder.py
build_scoped_package(full_package, role): strips irrelevant fields before each agent call.
"""

def build_scoped_package(full_pkg: str, role: str) -> str:
    """Optimization 2: Scoped data packages to reduce token context by ~50%."""
    # Boss, Risk, and BullRebuttal need full context
    if role in ["Boss", "Risk", "BullRebuttal"]:
        return full_pkg

    lines = full_pkg.split('\n')
    scoped_lines = []
    
    for line in lines:
        lower_line = line.lower()
        
        # Always keep base identifiers
        if "ticker:" in lower_line or "sector:" in lower_line or "held position:" in lower_line:
            scoped_lines.append(line)
            continue
            
        if role == "Technician":
            if any(k in lower_line for k in ["model score", "vix", "regime", "bullish", "bearish", "price", "volatility", "+", "-"]):
                scoped_lines.append(line)
                
        elif role == "Fundamentalist":
            if any(k in lower_line for k in ["earnings", "news", "analyst", "sentiment", "summary", "model score"]):
                scoped_lines.append(line)
                
        elif role == "Macro":
            if any(k in lower_line for k in ["regime", "vix", "macro"]):
                scoped_lines.append(line)
                
        elif role == "Bear":
            if any(k in lower_line for k in ["vix", "regime", "earnings", "news", "analyst", "bearish", "-", "summary"]):
                scoped_lines.append(line)

    return "\n".join(scoped_lines) if scoped_lines else full_pkg