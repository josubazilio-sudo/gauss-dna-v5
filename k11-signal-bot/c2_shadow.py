"""RFC K12 — C2: gate de entrada em MODO SOMBRA (somente observacao).

C2 (hipotese do diagnostico 07/10/2026) = exigir quality_final >= 75 e
sinalizar/suspender timeframe 1h — os UNICOS dois filtros com sinal negativo
NOS DOIS periodos (treino 15-30/09 e teste 01-07/10). E tightening, nunca
afrouxamento de gate.

Este modulo NAO altera nenhuma decisao: para cada sinal emitido (universo SEM
o gate, ou seja, cada trade aberto no livro) registra em k11_c2_shadow.json o
que o gate C2 teria feito — WOULD_BLOCK ou WOULD_ALLOW — junto dos campos
necessarios para a validacao fora da amostra.

Criterio de aprovacao da RFC (Fase 4): acumular >= 40 sinais novos fora da
amostra (>= 10 de cada timeframe) e comparar PF/R do subconjunto WOULD_ALLOW
com o periodo completo; REPROVAR se o gate derrubar o R total.
Analise: python c2_shadow_report.py

Aditivo: se este modulo faltar, trade_tracker apenas avisa e segue.
"""
import json
import logging
import os
import time

logger = logging.getLogger(__name__)

# None => derivado do livro (k11_trades.json): sombra sempre acompanha o
# arquivo de trades (testes usam livro em tmp e nao poluem o diretorio).
ARQUIVO_C2 = None
QUALITY_MIN = 75
TFS_SUSPEITOS = ("1h",)
MINIMO_SINAIS = 40
MINIMO_POR_TF = 10


def arquivo_c2() -> str:
    if ARQUIVO_C2:
        return ARQUIVO_C2
    import trade_tracker
    base = os.path.dirname(os.path.abspath(trade_tracker.ARQUIVO)) or "."
    return os.path.join(base, "k11_c2_shadow.json")


def avaliar_c2(sinal: dict) -> dict:
    """Retorna a decisao HIPOTETICA do gate C2 para um sinal emitido."""
    qualidade = sinal.get("quality_final")
    qualidade = 0 if qualidade is None else int(qualidade)
    tf = str(sinal.get("timeframe") or "")
    motivos = []
    if qualidade < QUALITY_MIN:
        motivos.append(f"QUALITY_ABAIXO_MIN: quality_final {qualidade} < {QUALITY_MIN}")
    if tf in TFS_SUSPEITOS:
        motivos.append(f"TF_SUSPEITO: timeframe {tf} (sinal negativo treino+teste)")
    return {
        "would_block": bool(motivos),
        "motivos": motivos,
        "quality_final": qualidade,
        "timeframe": tf,
    }


def _carregar() -> list:
    caminho = arquivo_c2()
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"c2_shadow: {caminho} ilegivel: {e}")
    return []


def _salvar(eventos: list) -> None:
    caminho = arquivo_c2()
    tmp = caminho + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(eventos, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)


def registrar(entry: dict) -> bool:
    """Registra o evento-sombra de um trade emitido. Idempotente por trade id."""
    eventos = _carregar()
    trade_id = entry.get("id")
    if any(e.get("trade_id") == trade_id for e in eventos):
        return False
    ev = avaliar_c2(entry)
    ev.update(
        ts=time.time(),
        trade_id=trade_id,
        symbol=entry.get("symbol"),
        direcao=entry.get("direcao"),
        score=entry.get("score"),
        entry_quality=entry.get("entry_quality"),
        risco_pct=entry.get("risco_pct_aplicado"),
    )
    eventos.append(ev)
    _salvar(eventos)
    return True
