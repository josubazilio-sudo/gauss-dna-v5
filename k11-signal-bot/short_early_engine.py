"""
K12 SHORT EARLY — estágio 1 de 2 (detecção antecipada)
========================================================
Detecta início do deslocamento vendedor ANTES de BOS/CHoCH e demais
hard gates. Emite APENAS alerta ⚠️ (nunca sinal operacional, nem ordem,
nem registro em trades).

Estágio 2 (SHORT CONFIRMADO) = pipeline existente + final_emission_gate
(BOS/CHoCH, liquidez/zona, EQ>=75, RR [2.0,3.0], ADX>=18, MACD, RVOL,
TF=30m/1h). EARLY não bypassa esses gates.

Diagnóstico SHORT não-executável:
  EARLY_DETECTED | BOS_MISSING | LIQUIDITY_MISSING | EQ_LOW |
  RR_LOW | RR_HIGH | MACD_INCOMPATIBLE | RVOL_LOW | OTHER

Métricas: short_early_metrics.jsonl / short_early_state.json
"""

import json
import logging
import os
from datetime import datetime, timezone

import numpy as np

logger = logging.getLogger(__name__)

_DIR = os.path.dirname(os.path.abspath(__file__))
ARQUIVO_METRICAS = os.path.join(_DIR, "short_early_metrics.jsonl")
ARQUIVO_STATE = os.path.join(_DIR, "short_early_state.json")

TF_PRINCIPAL = "30m"
EARLY_MIN_SINAIS = 4
EARLY_DEDUP_HORAS = 6

SINAIS_EARLY = (
    "perda_estrutura",
    "pressao_vendedora",
    "perda_ema_curta",
    "macd_virando_bear",
    "macd_hist_deteriorando",
    "rvol_expansao",
    "impulso_bearish",
    "liquidez_proxima",
)


def _append_metrica(evento: dict):
    try:
        linha = json.dumps(evento, ensure_ascii=False, default=str) + "\n"
        with open(ARQUIVO_METRICAS, "a", encoding="utf-8") as f:
            f.write(linha)
            f.flush()
    except Exception as e:
        logger.warning(f"SHORT_EARLY metrics: {e}")


def _load_state() -> dict:
    try:
        if os.path.exists(ARQUIVO_STATE):
            with open(ARQUIVO_STATE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"pendentes": {}}


def _save_state(state: dict):
    try:
        with open(ARQUIVO_STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, default=str, indent=2)
    except Exception as e:
        logger.warning(f"SHORT_EARLY state save: {e}")


def _chave(symbol: str, tf: str) -> str:
    return f"{symbol}|{tf}"


def detectar_early(symbol: str, df, tf: str = TF_PRINCIPAL) -> dict:
    vazio = {
        "symbol": symbol, "timeframe": tf, "direcao": "SHORT",
        "early": False, "sinais": [], "n_sinais": 0, "preco_atual": None,
        "dist_estrutura_pct": None, "rvol": None, "macd": None,
        "ema": None, "status": "SEM_EARLY",
    }
    if df is None or len(df) < 30:
        return vazio

    r = df.iloc[-1]
    r1 = df.iloc[-2]
    c = float(r["close"])
    o = float(r["open"])
    h = float(r["high"])
    lo = float(r["low"])
    atr_v = r.get("atr", np.nan)
    atr = float(atr_v) if atr_v is not None and not np.isnan(atr_v) else 0.0
    e10 = float(r.get("ema10", c))
    macd_h = float(r.get("macd_hist", 0.0))
    macd_h1 = float(r1.get("macd_hist", macd_h))
    macd_h2 = float(df["macd_hist"].iloc[-3]) if len(df) >= 3 else macd_h1
    macd_sig = float(r.get("macd_signal", 0.0))
    rvol_v = r.get("rvol", np.nan)
    rvol = float(rvol_v) if rvol_v is not None and not np.isnan(rvol_v) else 0.0
    rvol_ma = float(df["rvol"].iloc[-20:].mean()) if len(df) >= 20 else rvol

    sinais = []

    swing_low = float(df["low"].iloc[-20:-6].min()) if len(df) >= 26 else lo
    swing_high = float(df["high"].iloc[-20:-6].max()) if len(df) >= 26 else h
    rejeicao_resistencia = h >= swing_high * 0.998 and c < h and c < o
    perda_swing = c < swing_low
    if perda_swing or rejeicao_resistencia:
        sinais.append("perda_estrutura")

    corpo = abs(c - o)
    corpo1 = abs(float(r1["close"]) - float(r1["open"]))
    body_ratio = corpo / (h - lo) if (h - lo) > 0 else 0.0
    if c < o and corpo >= corpo1 * 0.9 and body_ratio >= 0.45:
        sinais.append("pressao_vendedora")

    if c < e10:
        sinais.append("perda_ema_curta")

    virando = (macd_h < 0 and macd_h < macd_h1) or (macd_h1 >= 0 and macd_h < 0) or (
        macd_h < macd_sig and macd_h1 >= macd_sig
    )
    if virando:
        sinais.append("macd_virando_bear")

    if macd_h < macd_h1 <= macd_h2 or (macd_h < 0 and macd_h < macd_h1):
        sinais.append("macd_hist_deteriorando")

    if rvol > 0 and rvol_ma > 0 and rvol >= rvol_ma * 1.15 and rvol >= 0.7:
        sinais.append("rvol_expansao")

    if (c < o) and (corpo >= (atr * 0.5 if atr > 0 else 0)) and body_ratio >= 0.5:
        sinais.append("impulso_bearish")

    dist_liq = abs(c - swing_low) / swing_low if swing_low > 0 else 1.0
    if dist_liq <= 0.005 or c < swing_low:
        sinais.append("liquidez_proxima")

    sinais = list(dict.fromkeys(sinais))
    n = len(sinais)
    early = n >= EARLY_MIN_SINAIS
    dist_estr = ((c - swing_low) / c * 100.0) if swing_low > 0 and c > 0 else None

    return {
        "symbol": symbol,
        "timeframe": tf,
        "direcao": "SHORT",
        "early": early,
        "sinais": sinais,
        "n_sinais": n,
        "preco_atual": c,
        "swing_low": swing_low,
        "dist_estrutura_pct": round(dist_estr, 4) if dist_estr is not None else None,
        "rvol": round(rvol, 3),
        "macd_hist": round(macd_h, 6),
        "macd_signal": round(macd_sig, 6),
        "macd": "bearish" if macd_h < macd_sig else "neutro/bull",
        "ema10": e10,
        "ema": "perdida" if c < e10 else "segura",
        "atr": atr,
        "status": "EARLY_DETECTED" if early else "SEM_EARLY",
        "ts": datetime.now(timezone.utc).isoformat(),
    }


def formatar_short_early(early: dict) -> str | None:
    if not early.get("early"):
        return None
    symbol = (early.get("symbol") or "?").replace("/USDT:USDT", "").replace("/USDT", "")
    tf = early.get("timeframe", TF_PRINCIPAL)
    motivos = early.get("sinais") or []
    motivos_txt = "\n".join(f"• {m.replace('_', ' ')}" for m in motivos)
    preco = early.get("preco_atual")
    dist = early.get("dist_estrutura_pct")
    rvol = early.get("rvol")
    macd = early.get("macd")
    ema = early.get("ema")
    sep = "━━━━━━━━━━━━━━"
    return (
        f"⚠️ K12 SHORT EARLY\n"
        f"{symbol}\n"
        f"TF {tf}\n\n"
        f"Motivos detectados:\n{motivos_txt}\n\n"
        f"{sep}\n"
        f"💰 Preço atual: {preco}\n"
        f"📏 Dist. estrutura: {dist if dist is not None else '—'}%\n"
        f"📈 RVOL: {rvol}\n"
        f"📉 MACD: {macd}\n"
        f"〽️ EMA: {ema}\n\n"
        f"Status: AGUARDAR CONFIRMAÇÃO\n"
        f"— não é sinal de entrada —"
    )


def registrar_early(early: dict) -> bool:
    if not early.get("early"):
        return False
    state = _load_state()
    chave = _chave(early["symbol"], early.get("timeframe", TF_PRINCIPAL))
    now = datetime.now(timezone.utc)
    prev = state["pendentes"].get(chave)
    if prev:
        try:
            prev_ts = datetime.fromisoformat(str(prev["ts"]).replace("Z", "+00:00"))
            if (now - prev_ts).total_seconds() < EARLY_DEDUP_HORAS * 3600:
                return False
        except Exception:
            pass
    state["pendentes"][chave] = early
    _save_state(state)
    _append_metrica({
        "evento": "early_detected",
        "symbol": early["symbol"],
        "timeframe": early.get("timeframe"),
        "price_at_early": early.get("preco_atual"),
        "ts_early": early.get("ts") or now.isoformat(),
        "sinais": early.get("sinais"),
        "n_sinais": early.get("n_sinais"),
    })
    try:
        import pipeline_funnel as _pf
        _pf.incrementar("EARLY_DETECTED")
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL early: {e}")
    return True


def diagnosticar_short_nao_executavel(candidato: dict, early_previo: bool = False) -> str:
    """
    Motivo EXATO (primeira etapa do funil que falhou) + códigos legados.
    Ordem = ordem do funil RFC: structure → liquidity → EQ → RR → RVOL → MACD.
    """
    if not candidato:
        return "OTHER"

    motivos = " ".join(
        str(m) for m in (candidato.get("motivos_rejeicao") or candidato.get("motivos") or [])
    ).lower()
    audit = candidato.get("audit_10of10") or {}
    rr = candidato.get("rr_real")
    if rr is None:
        rr = candidato.get("rr") or 0
    try:
        rr = float(rr)
    except (TypeError, ValueError):
        rr = 0.0
    eq = candidato.get("entry_quality") or 0
    rvol = candidato.get("rvol") or 0
    bos_ok = bool(candidato.get("bos_ok")) or audit.get("BOS/CHoCH") == "PASS"
    liq_ok = bool(candidato.get("sweep_ok")) or audit.get("Liquidity Sweep") == "PASS"
    zona_ok = bool(candidato.get("tem_zona_institucional")) or (
        audit.get("Order Block") == "PASS" or audit.get("FVG") == "PASS"
    )
    macd_contra = "macd" in motivos and (
        "contra" in motivos or "nao confirma" in motivos or "incompat" in motivos
    )
    tf = str(candidato.get("timeframe") or "")
    if tf and tf not in ("30m", "1h"):
        return "TF_NAO_OPERACIONAL"
    if not bos_ok:
        return "BOS_MISSING"
    if not liq_ok:
        return "LIQUIDITY_MISSING"
    if not zona_ok:
        return "ZONE_MISSING"
    if eq < 75:
        return "EQ_LOW"
    if rr > 3.0:
        return "RR_HIGH"
    if 0 < rr < 2.0:
        return "RR_LOW"
    if rvol < 0.50:
        return "RVOL_LOW"
    if macd_contra:
        return "MACD_INCOMPATIBLE"
    if early_previo or candidato.get("early") or (
        candidato.get("sinais") and len(candidato["sinais"]) >= EARLY_MIN_SINAIS
    ):
        # early_previo sem falha de hard gate = candidato no funil
        # (aprovado pode ainda ser False por score/soft — reportar depois)
        if candidato.get("aprovado") is False:
            score = candidato.get("score") or 0
            if score and score < 70:
                return "SCORE_LOW"
            motivos_rej = " | ".join(
                str(m) for m in (candidato.get("motivos_rejeicao") or [])
            )
            if motivos_rej:
                return f"ENGINE_REJECTED: {motivos_rej[:160]}"
            return "ENGINE_NOT_APPROVED"
        return "EARLY_DETECTED"
    if candidato.get("aprovado") is False:
        score = candidato.get("score") or 0
        if score and score < 70:
            return "SCORE_LOW"
        motivos_rej = " | ".join(str(m) for m in (candidato.get("motivos_rejeicao") or []))
        if motivos_rej:
            return f"ENGINE_REJECTED: {motivos_rej[:160]}"
        return "ENGINE_NOT_APPROVED"
    return "OTHER"


def diagnosticar_motivo_exato(candidato: dict, early_previo: bool = False) -> str:
    """Texto humano do porquê de um candidato EARLY não avançar no funil."""
    code = diagnosticar_short_nao_executavel(candidato, early_previo=early_previo)
    if code.startswith("ENGINE_REJECTED:"):
        return code.split(":", 1)[1].strip()
    motivos = candidato.get("motivos_rejeicao") or []
    if motivos:
        return f"{code}: {motivos[0]}"
    return code


def confirmar_se_bos(candidato: dict) -> bool:
    audit = candidato.get("audit_10of10") or {}
    return bool(candidato.get("bos_ok")) or audit.get("BOS/CHoCH") == "PASS"


def registrar_confirmacao(candidato: dict, price_at_confirm: float = None) -> bool:
    state = _load_state()
    chave = _chave(candidato.get("symbol", ""), candidato.get("timeframe", TF_PRINCIPAL))
    pend = state["pendentes"].get(chave)
    if not pend:
        return False
    price_early = pend.get("preco_atual")
    price_c = price_at_confirm
    if price_c is None:
        price_c = candidato.get("entrada") or candidato.get("preco_atual")
    dist_pct = None
    mfe_favoravel_pct = None
    if price_early and price_c:
        dist_pct = (price_early - price_c) / price_early * 100.0
        mfe_favoravel_pct = dist_pct if dist_pct > 0 else 0.0

    bos = confirmar_se_bos(candidato)
    executavel = bool(candidato.get("aprovado"))
    diag_code = (
        "CONFIRMED_EXECUTABLE"
        if executavel
        else diagnosticar_short_nao_executavel(candidato, early_previo=True)
    )

    _append_metrica({
        "evento": "early_confirmado",
        "symbol": candidato.get("symbol"),
        "timeframe": candidato.get("timeframe"),
        "price_at_early": price_early,
        "price_at_confirm": price_c,
        "dist_early_confirm_pct": round(dist_pct, 4) if dist_pct is not None else None,
        "mfe_apos_early_pct": round(mfe_favoravel_pct, 4) if mfe_favoravel_pct is not None else None,
        "bos_confirmado": bos,
        "executavel": executavel,
        "diagnostico": diag_code,
        "motivo_exato": diagnosticar_motivo_exato(candidato, early_previo=True),
        "selector_ok": bool(candidato.get("selector_ok")),
        "emitido": bool(candidato.get("emitido")),
        "ts": datetime.now(timezone.utc).isoformat(),
    })

    try:
        import pipeline_funnel as _pf
        _pf.incrementar("EARLY_TO_CONFIRMATION")
        if bos:
            _pf.incrementar("CONFIRMED_STRUCTURE")
            etapa, motivo = _pf.avaliar_candidato_early(candidato, early_previo=True)
            for et in _pf.etapas_passadas_ate(etapa):
                if et in ("LIQUIDITY_ZONE_OK", "EQ_OK", "RVOL_OK", "RR_OK"):
                    _pf.incrementar(et)
            if etapa != "SELECTOR_OK":
                _pf.registrar_motivo_nao_conversao(
                    candidato.get("symbol") or "",
                    candidato.get("timeframe") or TF_PRINCIPAL,
                    motivo,
                    etapa,
                )
        else:
            _pf.registrar_motivo_nao_conversao(
                candidato.get("symbol") or "",
                candidato.get("timeframe") or TF_PRINCIPAL,
                "BOS/CHoCH ausente na confirmação",
                "CONFIRMED_STRUCTURE",
            )
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL confirmacao: {e}")

    del state["pendentes"][chave]
    _save_state(state)
    return True


def registrar_diagnostico(candidato: dict, early_previo: bool = False) -> str:
    codigo = diagnosticar_short_nao_executavel(candidato, early_previo=early_previo)
    motivo = diagnosticar_motivo_exato(candidato, early_previo=early_previo)
    _append_metrica({
        "evento": "short_diagnostico",
        "symbol": candidato.get("symbol"),
        "timeframe": candidato.get("timeframe"),
        "direcao": candidato.get("direcao"),
        "diagnostico": codigo,
        "motivo_exato": motivo,
        "early_previo": early_previo,
        "aprovado": bool(candidato.get("aprovado")),
        "score": candidato.get("score"),
        "rr": candidato.get("rr") or candidato.get("rr_real"),
        "eq": candidato.get("entry_quality"),
        "rvol": candidato.get("rvol"),
        "ts": datetime.now(timezone.utc).isoformat(),
    })
    if early_previo and codigo not in ("EARLY_DETECTED", "CONFIRMED_EXECUTABLE"):
        try:
            import pipeline_funnel as _pf
            _pf.registrar_motivo_nao_conversao(
                candidato.get("symbol") or "",
                candidato.get("timeframe") or TF_PRINCIPAL,
                motivo,
                codigo,
            )
        except Exception as e:
            logger.warning(f"PIPELINE_FUNNEL diagnostico: {e}")
    return codigo


def calcular_metricas() -> dict:
    early_n = 0
    bos_n = 0
    exec_n = 0
    dists = []
    mfes = []
    falsos = 0
    diags: dict = {}
    if not os.path.exists(ARQUIVO_METRICAS):
        return {
            "early_detectados": 0,
            "confirmaram_bos": 0,
            "viraram_executaveis": 0,
            "dist_media_early_confirm_pct": None,
            "mfe_medio_apos_early_pct": None,
            "falsos_rompimentos": 0,
            "diagnosticos": {},
        }
    try:
        with open(ARQUIVO_METRICAS, encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    ev = json.loads(linha)
                except Exception:
                    continue
                et = ev.get("evento")
                if et == "early_detected":
                    early_n += 1
                elif et == "early_confirmado":
                    if ev.get("bos_confirmado"):
                        bos_n += 1
                    if ev.get("executavel"):
                        exec_n += 1
                    if ev.get("dist_early_confirm_pct") is not None:
                        d = float(ev["dist_early_confirm_pct"])
                        dists.append(d)
                        if d < -0.05:
                            falsos += 1
                    if ev.get("mfe_apos_early_pct") is not None:
                        mfes.append(float(ev["mfe_apos_early_pct"]))
                elif et == "short_diagnostico":
                    code = ev.get("diagnostico") or "OTHER"
                    diags[code] = diags.get(code, 0) + 1
                    if ev.get("early_previo"):
                        chave_e = f"{code} (early)"
                        diags[chave_e] = diags.get(chave_e, 0) + 1
    except Exception as e:
        logger.warning(f"SHORT_EARLY metricas: {e}")

    return {
        "early_detectados": early_n,
        "confirmaram_bos": bos_n,
        "viraram_executaveis": exec_n,
        "dist_media_early_confirm_pct": round(float(np.mean(dists)), 4) if dists else None,
        "mfe_medio_apos_early_pct": round(float(np.mean(mfes)), 4) if mfes else None,
        "falsos_rompimentos": falsos,
        "diagnosticos": diags,
    }


def resumo_metricas_texto() -> str:
    m = calcular_metricas()
    return (
        f"EARLY={m['early_detectados']} | BOS={m['confirmaram_bos']} | "
        f"EXEC={m['viraram_executaveis']} | "
        f"dist%={m['dist_media_early_confirm_pct']} | "
        f"MFE%={m['mfe_medio_apos_early_pct']} | "
        f"falsos={m['falsos_rompimentos']}"
    )
