"""
K12 Timing Gate — classificação EARLY / GOOD / LATE / VERY_LATE (RFC MIMO V2).

Mede o timing do ponto de entrada como dimensão INDEPENDENTE do score e do
Entry Quality (que são compostos e mascaram a extensão pura do movimento).
Nunca altera score, EQ, gates, thresholds ou geometria — só classifica.

Política operacional:
    EARLY      -> operável (envio normal)
    GOOD       -> operável (envio normal)
    LATE       -> shadow (sem card operacional, fica registrado)
    VERY_LATE  -> rejeitado (sai do funil, motivo registrado)

Evidência (RFC_TIMING_CLASSIFICATION_MIMO_V2, secao 6): sobre 5.636
candidatos em 631 ativos, a regra mantem 88,6% dos aprovados operáveis e
rejeita 2,3%. Limiares ancorados na extensão preço x EMA21 em ATR.
"""

from typing import Any, Dict, Optional

# Âncora da classificação: distância |entrada - EMA21| em múltiplos de ATR.
LIMIARES_EXTENSAO = {
    "EARLY": 0.5,
    "GOOD": 1.0,
    "LATE": 1.5,
}

# Guardrails estruturais.
BOS_IDADE_MAX_OPERAVEL = 6     # acima disso a estrutura é velha: nunca EARLY/GOOD
PCT_TP1_MAX_OPERAVEL = 0.5     # metade do caminho até TP1 já percorrida = tarde demais

# Sentinela de ausência de dado herdada de k10_engine._bos_idade
# (constante BOS_IDADE_AUSENTE = "nenhum BOS/CHoCH nas últimas 15 velas").
# Não é uma idade: 99 >= 99 significa BOS_AGE_UNKNOWN e NUNCA pode ser
# lido como "BOS há 99 velas". Idade real possível na janela: 0..14.
BOS_IDADE_AUSENTE = 99

BOS_ESTADO_VALID = "VALID"     # idade numérica real (0..14)
BOS_ESTADO_UNKNOWN = "UNKNOWN" # ausência: None ou sentinela >= 99

CLASSES = ("EARLY", "GOOD", "LATE", "VERY_LATE")
OPERAVEIS = frozenset({"EARLY", "GOOD"})


def _num(sinal: dict, chave: str) -> Optional[float]:
    valor = sinal.get(chave)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return float(valor) if valor == valor else None


def _extensao_atr(sinal: dict) -> Optional[float]:
    entrada, ema21, atr = _num(sinal, "entrada"), _num(sinal, "ema21"), _num(sinal, "atr")
    if entrada is None or ema21 is None or not atr or atr <= 0:
        return None
    return abs(entrada - ema21) / atr


def _pct_tp1(sinal: dict) -> Optional[float]:
    """Fração do caminho da origem (EMA21) até TP1 já percorrida pelo preço.

    LONG:  preço subiu de ema21 até tp1 -> (entrada - ema21) / (tp1 - ema21)
    SHORT: preço caiu de ema21 até tp1 -> (ema21 - entrada) / (ema21 - tp1)
    """
    entrada, ema21, tp1 = _num(sinal, "entrada"), _num(sinal, "ema21"), _num(sinal, "tp1")
    if entrada is None or ema21 is None or tp1 is None:
        return None
    percurso = (tp1 - ema21) if sinal.get("direcao") != "SHORT" else (ema21 - tp1)
    if abs(percurso) < 1e-12:
        return None
    percorrido = (entrada - ema21) if sinal.get("direcao") != "SHORT" else (ema21 - entrada)
    return percorrido / percurso


def _classe_por_extensao(extensao: float) -> str:
    if extensao <= LIMIARES_EXTENSAO["EARLY"]:
        return "EARLY"
    if extensao <= LIMIARES_EXTENSAO["GOOD"]:
        return "GOOD"
    if extensao <= LIMIARES_EXTENSAO["LATE"]:
        return "LATE"
    return "VERY_LATE"


def _estado_bos_idade(valor: Optional[float]) -> str:
    """VALID = idade real; UNKNOWN = ausência (None ou sentinela >= 99)."""
    if valor is None or valor >= BOS_IDADE_AUSENTE:
        return BOS_ESTADO_UNKNOWN
    return BOS_ESTADO_VALID


def classificar(sinal: dict) -> Dict[str, Any]:
    """Classifica o timing do candidato. Nunca lança — falha vira classe 'DESC'."""
    try:
        extensao = _extensao_atr(sinal)
        pct_tp1 = _pct_tp1(sinal)
        bos_idade = _num(sinal, "bos_idade")
        bos_estado = _estado_bos_idade(bos_idade)
        zona_dist = _num(sinal, "zona_dist_atr")
        confirmado = bool(sinal.get("bull_candle") or sinal.get("pullback_long"))

        if extensao is None:
            return {
                "classe": "DESC",
                "operavel": False,
                "motivo": "Sem extensão (entrada/EMA21/ATR indisponível)",
                "extensao_atr": None,
                "pct_tp1": pct_tp1,
                "bos_idade": bos_idade,
                "bos_idade_estado": bos_estado,
                "zona_dist_atr": zona_dist,
                "candle_confirmado": confirmado,
            }

        classe = _classe_por_extensao(extensao)
        motivos = []

        # Guardrail de idade do BOS: só com idade REAL (estado VALID).
        # Ausência (None/sentinela) não afirma atraso — ausência ≠ atraso.
        # Precedência idêntica ao Entry Quality: `bos_ok` = BOS confirmado
        # NESTA vela prevalece sobre a janela de swing.
        bos_efetivo = None
        if sinal.get("bos_ok"):
            bos_efetivo = 0
        elif bos_estado == BOS_ESTADO_VALID:
            bos_efetivo = bos_idade
        if bos_efetivo is not None and bos_efetivo > BOS_IDADE_MAX_OPERAVEL and classe in OPERAVEIS:
            classe = "LATE"
            motivos.append(f"BOS há {bos_efetivo:.0f} velas (> {BOS_IDADE_MAX_OPERAVEL})")

        if pct_tp1 is not None and pct_tp1 > PCT_TP1_MAX_OPERAVEL and classe != "VERY_LATE":
            classe = "VERY_LATE"
            motivos.append(f"{pct_tp1 * 100:.0f}% do caminho até TP1 já percorrido")

        return {
            "classe": classe,
            "operavel": classe in OPERAVEIS,
            "motivo": " | ".join(motivos) or None,
            "extensao_atr": round(extensao, 3),
            "pct_tp1": round(pct_tp1, 3) if pct_tp1 is not None else None,
            "bos_idade": bos_idade,
            "bos_idade_estado": bos_estado,
            "zona_dist_atr": round(zona_dist, 3) if zona_dist is not None else None,
            "candle_confirmado": confirmado,
        }
    except Exception as exc:  # nunca derruba o ciclo
        return {
            "classe": "DESC",
            "operavel": False,
            "motivo": f"timing_gate erro: {type(exc).__name__}",
            "extensao_atr": None,
            "pct_tp1": None,
            "bos_idade": None,
            "bos_idade_estado": BOS_ESTADO_UNKNOWN,
            "zona_dist_atr": None,
            "candle_confirmado": False,
        }


def anotar(sinal: dict) -> dict:
    """Grava `timing_class`/`timing_operavel`/`timing_detalhes` no próprio dict."""
    detalhes = classificar(sinal)
    sinal["timing_class"] = detalhes["classe"]
    sinal["timing_operavel"] = detalhes["operavel"]
    sinal["timing_detalhes"] = detalhes
    return sinal


def particionar(aprovados: list, registrar_motivo=None) -> tuple:
    """Classifica e particiona os candidatos aprovados.

    Retorna (operaveis, late, muito_tarde). EARLY/GOOD ficam operáveis,
    LATE vai para shadow e VERY_LATE sai do funil — nenhum gate existente
    é alterado, a lista só é particionada.

    `registrar_motivo(symbol, tf, motivo, etapa)` é opcional e recebe os
    candidatos que saem do fluxo operacional (observabilidade).
    """
    operaveis, late, muito_tarde = [], [], []
    for sinal in aprovados or []:
        anotar(sinal)
        classe = sinal.get("timing_class")
        if classe in OPERAVEIS:
            operaveis.append(sinal)
        elif classe == "LATE":
            late.append(sinal)
        else:
            muito_tarde.append(sinal)

    if registrar_motivo:
        for sinal, rotulo in (
            *((s, "TIMING LATE (shadow)") for s in late),
            *((s, "TIMING VERY_LATE (rejeitado)") for s in muito_tarde),
        ):
            detalhe = (sinal.get("timing_detalhes") or {}).get("motivo") or "extensao alem do limite"
            try:
                registrar_motivo(
                    sinal.get("symbol") or "",
                    sinal.get("timeframe") or "30m",
                    f"{rotulo}: {detalhe}",
                    "TIMING",
                )
            except Exception:
                pass  # observabilidade nunca derruba o ciclo

    return operaveis, late, muito_tarde
