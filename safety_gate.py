"""
safety_gate.py — Deterministic rule checker. No LLM.
Runs before every trade submission. If ANY rule triggers, trade is BLOCKED.
No exceptions. Each rule is independently testable.
"""

from typing import Optional


def safety_gate(
    verdict: dict,
    portfolio: dict,
    config: dict,
) -> dict:
    """
    Check a single trade decision against all 9 safety rules
    (Rule 0 fail-closed state check + Rules 1-8).

    verdict:   allocator output dict (side, conviction, size_pct, is_fallback, etc.)
    portfolio: current portfolio state (cash_pct, drawdown_from_peak_pct, trades_today, etc.)
    config:    trading_config dict

    Returns:
        {
            "approved": bool,
            "block_reason": str or None,
            "final_size_pct": float,
            "warnings": list[str],
        }
    """
    blocks:   list[str] = []
    warnings: list[str] = []
    size_pct = float(verdict.get("size_pct", 0.0))

    # Rule 0: Fail closed on incomplete portfolio state.
    # If the broker API errored, these keys are missing and every rule below
    # would otherwise silently default to its MOST PERMISSIVE value
    # (cash_pct=100, drawdown=0, trades_today=0). We must never trade when we
    # cannot verify safety, so block outright.
    required_keys = ["cash_pct", "drawdown_from_peak_pct", "trades_today"]
    if verdict.get("asset_class") == "crypto":
        required_keys.append("crypto_exposure_pct")
    missing = [k for k in required_keys if k not in portfolio]
    if portfolio.get("state_ok") is False or missing:
        reason = "broker state unavailable" if portfolio.get("state_ok") is False \
            else f"missing {', '.join(missing)}"
        return {
            "approved":       False,
            "block_reason":   f"Incomplete portfolio state ({reason}) — failing closed",
            "final_size_pct": 0.0,
            "warnings":       [],
        }

    # Rule 1: Must be a buy verdict
    if verdict.get("side") != "buy":
        blocks.append(f"Non-buy verdict '{verdict.get('side')}'")

    # Rule 2: Fallback verdicts never execute
    if verdict.get("is_fallback", False):
        blocks.append("Fallback verdict — no execution during API outage")

    # Rule 3: Conviction floor
    conviction = int(verdict.get("conviction", 0))
    min_conv   = int(config.get("min_conviction", 7))
    if conviction < min_conv:
        blocks.append(f"Conviction {conviction} below floor {min_conv}")

    # Rule 4: Max position size (cap and warn, don't block)
    max_pos = float(config.get("max_position_pct", 5.0))
    if size_pct > max_pos:
        warnings.append(f"Size capped from {size_pct:.1f}% to {max_pos:.1f}%")
        size_pct = max_pos

    # Rule 5: Crypto exposure cap (checked AFTER size cap so we use final size)
    if verdict.get("asset_class") == "crypto":
        crypto_exp = float(portfolio.get("crypto_exposure_pct", 0.0))
        crypto_cap = float(config.get("max_crypto_pct", 10.0))
        if crypto_exp + size_pct > crypto_cap:
            blocks.append(
                f"Crypto exposure cap: {crypto_exp:.1f}% + {size_pct:.1f}% > {crypto_cap:.0f}%"
            )

    # Rule 6: Daily trade limit
    trades_today = int(portfolio.get("trades_today", 0))
    max_trades   = int(config.get("max_trades_per_day", 5))
    if trades_today >= max_trades:
        blocks.append(f"Daily trade limit reached ({trades_today}/{max_trades})")

    # Rule 7: Circuit breaker — portfolio drawdown
    drawdown = float(portfolio.get("drawdown_from_peak_pct", 0.0))
    max_dd   = float(config.get("max_drawdown_pct", 15.0))
    if drawdown > max_dd:
        blocks.append(f"Circuit breaker: drawdown {drawdown:.1f}% > limit {max_dd:.0f}%")

    # Rule 8: Cash reserve floor
    cash_pct      = float(portfolio.get("cash_pct", 100.0))
    min_cash      = float(config.get("min_cash_reserve_pct", 20.0))
    if cash_pct - size_pct < min_cash:
        adj = cash_pct - min_cash
        if adj < 0.5:
            blocks.append(
                f"Cash reserve floor: {cash_pct:.1f}% - {size_pct:.1f}% < {min_cash:.0f}% floor"
            )
        else:
            size_pct = adj
            warnings.append(f"Size reduced to {adj:.1f}% — cash floor protection")

    return {
        "approved":       len(blocks) == 0,
        "block_reason":   " | ".join(blocks) if blocks else None,
        "final_size_pct": round(size_pct, 2),
        "warnings":       warnings,
    }


def test_all_rules() -> None:
    """
    Smoke-test each rule independently (Rule 0 fail-closed + Rules 1-8).
    Prints PASS/FAIL for each rule.
    """
    base_portfolio = {
        "cash_pct": 60.0, "drawdown_from_peak_pct": 5.0,
        "trades_today": 1, "crypto_exposure_pct": 2.0,
    }
    base_config = {
        "min_conviction": 5, "max_position_pct": 5.0,
        "max_crypto_pct": 10.0, "max_trades_per_day": 5,
        "max_drawdown_pct": 15.0, "min_cash_reserve_pct": 20.0,
    }
    base_verdict = {
        "side": "buy", "conviction": 8, "size_pct": 3.0,
        "asset_class": "equity", "is_fallback": False,
    }

    tests = [
        # Rule 0: incomplete portfolio state must fail closed (block).
        ("Rule 0: incomplete state", base_verdict,
         {"cash_pct": 60.0}, base_config, False),  # missing drawdown + trades_today
        ("Rule 0: state_ok False", base_verdict,
         {**base_portfolio, "state_ok": False}, base_config, False),
        ("Rule 1: non-buy", {**base_verdict, "side": "pass"},           base_portfolio, base_config, False),
        ("Rule 2: fallback", {**base_verdict, "is_fallback": True},      base_portfolio, base_config, False),
        ("Rule 3: conviction", {**base_verdict, "conviction": 2},        base_portfolio, base_config, False),
        ("Rule 4: size cap (warn not block)", {**base_verdict, "size_pct": 8.0}, base_portfolio, base_config, True),
        ("Rule 5: crypto cap", {**base_verdict, "asset_class": "crypto", "size_pct": 2.0},
         {**base_portfolio, "crypto_exposure_pct": 9.0}, base_config, False),
        ("Rule 6: trade limit", base_verdict,
         {**base_portfolio, "trades_today": 5}, base_config, False),
        ("Rule 7: drawdown CB", base_verdict,
         {**base_portfolio, "drawdown_from_peak_pct": 20.0}, base_config, False),
        ("Rule 8: cash floor", {**base_verdict, "size_pct": 4.0},
         {**base_portfolio, "cash_pct": 20.3}, base_config, False),
    ]

    all_pass = True
    for name, v, p, c, expected_approved in tests:
        result   = safety_gate(v, p, c)
        approved = result["approved"]
        status   = "PASS" if approved == expected_approved else "FAIL"
        if status == "FAIL":
            all_pass = False
        print(f"  {status} — {name}: approved={approved}, "
              f"block={result['block_reason']}, warnings={result['warnings']}")

    print(f"\n  {f'All {len(tests)} rule tests passed ✓' if all_pass else 'FAILURES DETECTED ✗'}")


if __name__ == "__main__":
    test_all_rules()
