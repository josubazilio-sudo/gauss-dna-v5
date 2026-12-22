"""
K12 Pipeline Funnel — contadores agregados por etapa (RFC 23/09).

Etapas (candidato avança só se passar na anterior):
  EARLY_DETECTED → EARLY_TO_CONFIRMATION → CONFIRMED_STRUCTURE →
  LIQUIDITY_ZONE_OK → EQ_OK → RVOL_OK → RR_OK → SELECTOR_OK → EMITTED

Persistência: pipeline_funnel.json em TMP_DIR. Nunca lança — falha isolada
não derruba o ciclo. Não altera gates, não emite, não decide nada.
"""

import json
import logging
import os
import threading
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

from config import TMP_DIR

ARQUIVO_FUNIL = os.path.join(TMP_DIR, "pipeline_funnel.json")

ETAPAS = (
    "EARLY_DETECTED",
    "EARLY_TO_CONFIRMATION",
    "CONFIRMED_STRUCTURE",
    "LIQUIDITY_ZONE_OK",
    "EQ_OK",
    "RVOL_OK",
    "RR_OK",
    "SELECTOR_OK",
    "EMITTED",
)

_lock = threading.Lock()


def _load() -> dict:
    try:
        if os.path.exists(ARQUIVO_FUNIL):
            with open(ARQUIVO_FUNIL, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "contadores" in data:
                    return data
    except Exception:
        pass
    return {
        "contadores": {e: 0 for e in ETAPAS},
        "motivos_nao_conversao": {},
        "ultima_atualizacao": None,
    }


def _save(data: dict):
    try:
        data["ultima_atualizacao"] = datetime.now(timezone.utc).isoformat()
        tmp = ARQUIVO_FUNIL + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ARQUIVO_FUNIL)
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL save: {e}")


def incrementar(etapa: str, n: int = 1):
    """Incrementa um contador de etapa. Etapa desconhecida é ignorada."""
    if etapa not in ETAPAS or n <= 0:
        return
    try:
        with _lock:
            data = _load()
            data["contadores"][etapa] = data["contadores"].get(etapa, 0) + n
            _save(data)
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL incrementar({etapa}): {e}")


def registrar_motivo_nao_conversao(symbol: str, tf: str, motivo: str, etapa: str = ""):
    """
    Registra o motivo EXATO de um candidato EARLY não ter avançado.
    Chave: symbol|tf. Mantém histórico resumido por chave.
    """
    if not symbol or not motivo:
        return
    try:
        chave = f"{symbol}|{tf or '?'}"
        with _lock:
            data = _load()
            bucket = data.setdefault("motivos_nao_conversao", {})
            entradas = bucket.setdefault(chave, [])
            entradas.append({
                "motivo": str(motivo)[:200],
                "etapa": etapa,
                "ts": datetime.now(timezone.utc).isoformat(),
            })
            bucket[chave] = entradas[-5:]
            _save(data)
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL motivo: {e}")


def snapshot() -> dict:
    """Retorna cópia imutável dos contadores + motivos (para log/relatório)."""
    try:
        with _lock:
            data = _load()
            return {
                "contadores": dict(data.get("contadores") or {}),
                "motivos_nao_conversao": {
                    k: list(v) for k, v in (data.get("motivos_nao_conversao") or {}).items()
                },
                "ultima_atualizacao": data.get("ultima_atualizacao"),
            }
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL snapshot: {e}")
        return {"contadores": {e: 0 for e in ETAPAS}, "motivos_nao_conversao": {}}


def resumo_texto() -> str:
    """Linha compacta para log do runner."""
    s = snapshot()
    c = s.get("contadores") or {}
    partes = [f"{e}={c.get(e, 0)}" for e in ETAPAS]
    return " | ".join(partes)


def resetar():
    """Zera contadores (uso em testes/diagnóstico)."""
    try:
        with _lock:
            _save({
                "contadores": {e: 0 for e in ETAPAS},
                "motivos_nao_conversao": {},
                "ultima_atualizacao": datetime.now(timezone.utc).isoformat(),
            })
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL reset: {e}")


def avaliar_candidato_early(candidato: dict, early_previo: bool = False) -> tuple:
    """
    Avalia um candidato SHORT no funil e retorna (etapa_parou, motivo_exato).
    Não incrementa — o caller decide se registra (só para early_previo ou
    candidatos com direcao SHORT).
    Ordem dos checks = ordem das etapas do RFC.
    """
    if not candidato:
        return "EARLY_DETECTED", "candidato_vazio"

    if not early_previo and not candidato.get("early"):
        return "EARLY_DETECTED", "sem_early_previo"

    # EARLY_TO_CONFIRMATION: chegou como candidato no scan
    # (caller já filtra por SHORT + chave em state)

    audit = candidato.get("audit_10of10") or {}
    bos_ok = bool(candidato.get("bos_ok")) or audit.get("BOS/CHoCH") == "PASS"
    if not bos_ok:
        return "CONFIRMED_STRUCTURE", "BOS/CHoCH ausente"

    liq_ok = bool(candidato.get("sweep_ok")) or audit.get("Liquidity Sweep") == "PASS"
    zona_ok = bool(candidato.get("tem_zona_institucional")) or (
        audit.get("Order Block") == "PASS" or audit.get("FVG") == "PASS"
    )
    if not liq_ok or not zona_ok:
        return "LIQUIDITY_ZONE_OK", "liquidez e zona institucional obrigatórias (AND)"

    eq = candidato.get("entry_quality") or 0
    if eq < 75:
        return "EQ_OK", f"EQ {eq} < 75"

    rvol = candidato.get("rvol") or 0
    if rvol < 0.50:
        return "RVOL_OK", f"RVOL {rvol:.2f} < 0.50"

    rr = candidato.get("rr_real")
    if rr is None:
        rr = candidato.get("rr") or 0
    try:
        rr = float(rr)
    except (TypeError, ValueError):
        rr = 0.0
    if rr < 2.0 - 1e-9 or rr > 3.0 + 1e-9:
        return "RR_OK", f"RR {rr:.2f} fora de [2.0, 3.0]"

    # Todos os hard gates do funil passaram — próximo = SELECTOR
    return "SELECTOR_OK", "hard_gates_ok_aguarda_selector"


def etapas_passadas_ate(parou: str) -> list:
    """Lista de etapas do funil que já passaram antes de `parou` (exclusivo)."""
    if parou not in ETAPAS:
        return []
    idx = ETAPAS.index(parou)
    return list(ETAPAS[:idx])
