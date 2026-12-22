#!/usr/bin/env python3
"""Metricas LÍQUIDAS (R bruto − taxa em R) — funcoes puras, sem I/O.

O livro LEGADO grava `pnl_usdt` com risco legado fixo (2.70) nos registros
anteriores ao M5, enquanto `contabilidade_v2.risco_para_pnl` recalcula o
risco pelo notional. Por isso o liquido aqui e computado em R geometrico
(`r_obtido − taxas/risco`), nunca como `pnl_usdt / risco`.
"""
from __future__ import annotations

import os
import sys
from typing import Iterable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import contabilidade_v2 as _contab
except Exception:  # modulo indisponivel: sem parcela de taxa
    _contab = None

NAO_FECHADOS = ("ABERTO", "REVOKADO")


def _fechados(trades: Iterable[dict]) -> list:
    return [t for t in trades if t.get("resultado") not in NAO_FECHADOS]


def taxa_r_trade(t: dict) -> float:
    """Custo de taxa do trade em unidades de R (0 quando nao calculavel)."""
    if _contab is None:
        return 0.0
    risco = _contab.risco_para_pnl(t)
    if risco <= 0:
        return 0.0
    return round(_contab.taxas_trade(t) / risco, 4)


def r_liquido_trade(t: dict) -> float:
    """R liquido do trade.

    Usa o campo persistido `r_liquido` quando existe (registros da RFC de
    taxa real); caso contrario calcula on-the-fly
    `r_obtido − taxas/risco`. Nao regrava nada.
    """
    if t.get("r_liquido") is not None:
        return float(t["r_liquido"])
    return round(float(t.get("r_obtido") or 0.0) - taxa_r_trade(t), 4)


def metricas_liquidas(trades: Iterable[dict]) -> dict:
    """Metricas liquidas dos trades FECHADOS.

    Convencao de WR identica a `trade_tracker.metricas`: BE/timeout/zero
    nao contam como win; denominador e o total de fechados.
    """
    fech = _fechados(trades)
    r_vals = [r_liquido_trade(t) for t in fech]
    wins = sum(1 for r in r_vals if r > 0)
    losses = sum(1 for r in r_vals if r < 0)
    n = len(fech)
    r_total = round(sum(r_vals), 4)
    r_pos = sum(r for r in r_vals if r > 0)
    r_neg = abs(sum(r for r in r_vals if r < 0))
    return {
        "wr_liq": round(wins / n, 2) if n else 0.0,
        "pf_liq": round(r_pos / r_neg, 2) if r_neg > 0 else 0.0,
        "exp_liq": round(r_total / n, 4) if n else 0.0,
        "n_liq": n,
        "r_liq_total": round(r_total, 2),
        "wins_liq": wins,
        "losses_liq": losses,
    }
