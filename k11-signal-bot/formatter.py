"""
K10/K12 Formatter — Cartão limpo: Entrada, TP1, Stop
"""
from config import BE_TRIGGER_R, TP1_FRACAO_VOLUME

def formatar_cartao(r: dict, bot_name: str = "K10") -> str:
    if not r.get("aprovado"):
        return None

    symbol  = r["symbol"].replace("/USDT:USDT","").replace("/USDT","")
    direcao = r["direcao"]
    tf      = r.get("timeframe","30m")
    score   = r["score"]
    tier    = r.get("tier","BRONZE")
    entrada = r["entrada"]
    tp1     = r["tp1"]
    tp2     = r.get("tp2", tp1)
    be      = r.get("be", "")
    stop    = r["stop"]
    rr      = r.get("rr") if r.get("rr") else round(abs(tp1 - entrada) / abs(stop - entrada), 2) if stop != entrada else 0
    regime  = r.get("regime","—")
    setup   = r.get("setup_nome","—")
    smc     = r.get("confirmacoes_smc", [])
    capital = r.get("capital", 0)
    posicao = r.get("posicao", 0)
    alav    = r.get("alavancagem", 8)
    risco   = r.get("risco_usdt", 2.7)
    risco_pct = r.get("risco_pct_aplicado", 3.0)
    duracao = {"5m":"20–40min","15m":"1–2h","30m":"4–8h","1h":"6–12h","4h":"24–48h","1d":"3–7d"}.get(tf,"6–12h")
    prioridade = r.get("prioridade","")

    dir_emoji = "🟢 LONG" if direcao == "LONG" else "🔴 SHORT"

    tier_map = {
        "DIAMANTE": "💎 DIAMANTE",
        "PLATINA":  "🏅 PLATINA",
        "OURO":     "🥇 OURO",
        "PRATA":    "🥈 PRATA",
        "BRONZE":   "🥉 BRONZE",
    }
    conv_map = {
        "DIAMANTE": "ELITE 🔥",
        "PLATINA":  "MUITO ALTA 💎",
        "OURO":     "ALTA ✅",
        "PRATA":    "BOA ⚡",
        "BRONZE":   "MODERADA 🔶",
    }
    setup_label = {
        "TREND_FOLLOWING": "Trend Following",
        "RANGE_TRADING":   "Range Trading",
        "BREAKOUT":        "Breakout",
        "MEAN_REVERSION":  "Mean Reversion",
        "VIRADA":          "Virada",
    }.get(setup, setup)

    smc_block = "\n".join(f"✅ {item}" for item in smc) if smc else ""
    sep = "━━━━━━━━━━━━━━"
    prioridade_line = f"{prioridade}\n\n" if prioridade else ""

    # RFC reequilibrio 22/08 — classificação de qualidade nova (APEX/PRO/
    # SETUP), coexiste com o tier OURO/PRATA acima. Só aparece quando o
    # engine calculou (sempre calcula agora, mas fica defensivo p/ dicts
    # antigos/sintéticos sem esse campo).
    tier_q = r.get("tier_qualidade")
    tier_q_emoji = {"APEX": "🔥 APEX", "PRO": "🟢 PRO", "SETUP": "🟡 SETUP"}.get(tier_q)
    tier_q_line = f"{tier_q_emoji} | Quality Final: {r.get('quality_final')}/100\n\n" if tier_q_emoji else ""

    soft_avisos = r.get("motivos_soft") or []
    soft_block = (
        "⚠️ Avisos (penalizaram, não bloquearam):\n"
        + "\n".join(f"⚠️ {m}" for m in soft_avisos) + "\n\n"
    ) if soft_avisos else ""

    frac_tp1 = int(round(TP1_FRACAO_VOLUME * 100))

    # MIMO V2 — timing do ponto de entrada (RFC_TIMING_CLASSIFICATION_MIMO_V2).
    # Só EARLY/GOOD chegam ao card; os demais ficam em shadow/rejeitados.
    _timing_cls = r.get("timing_class")
    _timing_lbl = {"EARLY": "🟢 EARLY (entrada cedo)", "GOOD": "🟢 GOOD",
                   "LATE": "🟡 LATE", "VERY_LATE": "🔴 VERY_LATE"}.get(_timing_cls)
    _timing_ext = r.get("timing_detalhes", {}).get("extensao_atr")
    timing_line = (
        f"⏱ Timing: {_timing_lbl}"
        + (f" | extensão {_timing_ext:.2f} ATR" if isinstance(_timing_ext, (int, float)) else "")
        + "\n"
    ) if _timing_lbl else ""

    return (
        f"{SELO}\n\n"
        f"🏆 {symbol}\n\n"
        f"{prioridade_line}"
        f"{dir_emoji} | {tf} | {tier_map.get(tier,'🥉 BRONZE')}\n\n"
        f"⭐ Score: {score} | {conv_map.get(tier,'MODERADA 🔶')}\n\n"
        f"{tier_q_line}"
        f"EQ: {r.get('entry_quality',0)}/100 | EMA21:{r.get('eq_detalhes',{}).get('ema21',0):+d} OB:{r.get('eq_detalhes',{}).get('ob_fvg',0):+d} MACD:{r.get('eq_detalhes',{}).get('timing',0):+d} RSI:{r.get('eq_detalhes',{}).get('rsi',0):+d} BOS:{r.get('eq_detalhes',{}).get('bos',0):+d}\n"
        f"{timing_line}"
        f"{sep}\n\n"
        f"💰 Entrada: {entrada}\n"
        f"🎯 TP1: {tp1} (parcial {frac_tp1}%)\n"
        f"🎯 TP2: {tp2}\n"
        f"⚡ BE em: {be}\n"
        f"🛑 Stop: {stop}\n"
        f"⚖️ RR: {rr}\n\n"
        f"💵 Banca: {capital} USDT | 🚀 {alav}x\n"
        f"⚠️ Risco: {risco} USDT ({risco_pct:g}%)\n"
        f"📦 Posição: {posicao} USDT\n\n"
        f"{sep}\n\n"
        f"🌍 {regime}\n"
        f"📊 {setup_label} | ⏱️ {duracao}\n\n"
        f"{smc_block + chr(10) + chr(10) if smc_block else ''}"
        f"{soft_block}"
        f"{_leitura(r)}"
        f"{bot_name}"
    )

# Carimbo de versao no topo de todo cartao de sinal.
SELO = "🆕 K12 SÊNIOR v1"


def _leitura(r: dict) -> str:
    texto = r.get("gatilho_texto")
    if not texto:
        return ""
    if r.get("gatilho_ok"):
        return f"⭐ ENTRADA SENIOR: {texto}\n\n"
    return f"🧠 Fora da sequencia senior: {texto}\n\n"


def formatar_rejeicao(r: dict) -> str:
    return None


def _fmt_preco(p) -> str:
    """Precisão de exibição igual à do motor (k10_engine._prec): só formata
    para exibição — os valores validados em validar_emissao são os reais."""
    p = float(p)
    if p >= 1:
        casas = 2
    elif p >= 0.01:
        casas = 4
    elif p >= 0.001:
        casas = 6
    else:
        casas = 8
    return f"{p:.{casas}f}"


def corpo_operacional(r: dict) -> str:
    """Corpo único do cartão operacional (RFC_K12_CARTAO_OPERACIONAL_V2),
    compartilhado pelo cartão K12 e pelo APEX: níveis, RR do TP1/TP2,
    risco % e USDT e tamanho da posição. Exige entrada/stop/tp1/tp2 e os
    campos de dimensionamento — garantidos por validar_emissao antes da
    emissão."""
    entrada = float(r["entrada"])
    stop = float(r["stop"])
    tp1 = float(r["tp1"])
    tp2 = float(r["tp2"])
    risco = abs(entrada - stop)
    rr1 = abs(tp1 - entrada) / risco
    rr2 = abs(tp2 - entrada) / risco
    direcao = str(r.get("direcao") or "").upper()

    linhas = [
        f"💰 ENTRADA: {_fmt_preco(entrada)}",
        f"🛑 STOP: {_fmt_preco(stop)}",
        f"🎯 TP1: {_fmt_preco(tp1)}",
        f"🎯 TP2: {_fmt_preco(tp2)}",
    ]
    # O BE executa quando R >= BE_TRIGGER_R; só aparece quando o nível de
    # ativação cabe antes do TP1 (caso contrário a linha seria enganosa).
    if rr1 > BE_TRIGGER_R:
        be_nivel = (
            entrada + risco * BE_TRIGGER_R
            if direcao == "LONG"
            else entrada - risco * BE_TRIGGER_R
        )
        linhas.append(
            f"⚡ BREAKEVEN: {_fmt_preco(be_nivel)} "
            f"(ativa em R ≥ {BE_TRIGGER_R:g} → stop na entrada)"
        )
    linhas += [
        f"⚖️ RR até TP1: {rr1:.2f}",
        f"⚖️ RR até TP2: {rr2:.2f}",
        f"⚠️ RISCO: {float(r['risco_pct_aplicado']):g}% ({float(r['risco_usdt']):.2f} USDT)",
        f"📦 TAMANHO DA POSIÇÃO: {float(r['posicao']):.2f} USDT",
        # RFC K12_LIVRE §5 — estado REAL da operação. Preenchido pelo runner
        # APÓS o registo no tracker (REGISTRADO — ABERTO #id / NÃO REGISTRADO
        # — motivo). Sem esse campo o sinal é apenas calculado — nunca
        # apresentar risco previsto ou nível calculado como operação aberta.
        f"📍 ESTADO REAL: {r.get('estado_operacao') or 'SINAL CALCULADO — ainda não registado'}",
    ]
    return "\n".join(linhas)


def formatar_cartao_operavel(r: dict, avaliacao: dict) -> str:
    """RFC_K12_CARTAO_OPERACIONAL_V2 — cartao operacional unico do K12.

    Somente o necessario para executar e administrar a operacao: níveis,
    RR do TP1/TP2, risco % e USDT, tamanho da posição e decisão. Retorna
    None quando o sinal não é operável — sinal bloqueado (ex.: cap de
    exposição cheia) não gera nenhuma notificação, só log interno do
    runner. A validação matemática (geometria/risco) acontece em
    final_emission_gate.validar_emissao ANTES da chamada deste formatter."""
    if not avaliacao or not avaliacao.get("operar"):
        return None

    symbol = r["symbol"].replace("/USDT:USDT", "").replace("/USDT", "")
    direcao = r["direcao"]
    dir_emoji = "🟢 LONG" if direcao == "LONG" else "🔴 SHORT"
    uid = r.get("sinal_uid")
    uid_line = f"ID: {uid}\n" if uid else ""
    return (
        f"{SELO}\n\n"
        f"🏆 {symbol}\n\n"
        f"🔥 K12 OPERÁVEL\n\n"
        f"{uid_line}"
        f"{dir_emoji} | {r.get('timeframe', '30m')}\n\n"
        f"{corpo_operacional(r)}\n\n"
        f"{_leitura(r)}"
        f"✅ DECISÃO: OPERÁVEL\n\n"
        f"K12"
    )
