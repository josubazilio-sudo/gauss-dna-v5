"""RFC K12_GATE_LONG_E2 — gate de bloqueio de ENTRADAS LONG (modo papel).

Hipótese E2 (auditoria quantitativa 15/10/2026): o livro de 199 trades
fechados dá LONG PF_liq 0,576 / -36,29R e SHORT PF_liq 1,728 / +30,30R.
O replay E2 (sem novas entradas LONG) dá +30,33R total, +24,67R OOS,
drawdown 6,57R, com delta pareado IC95% [0,03; 0,58] (exclui 0).

Papel deste módulo
------------------
1. Decidir, de forma PURA, se um sinal LONG deve ser bloqueado na emissão.
2. Registrar cada LONG bloqueado (motivo, contexto, contrapfactual) de forma
   idempotente e persistente, para a comparação paper A/B/C.

Garantias
---------
- PADRÃO SEGURO: sem `LONG_GATE_ATIVO` no ambiente o gate fica DESLIGADO e o
  fluxo de produção é byte-idêntico ao baseline (nenhum arquivo é escrito).
- Só LONG: `direcao != "LONG"` nunca é bloqueado por este módulo.
- Nenhuma gestão pós-entrada: o módulo não é referenciado por
  `trade_tracker`/`gestao_trade` e roda ANTES do `registrar()`.
- Nunca lança exceção no caminho de gravação (padrão `pipeline_funnel`).

Contrapfactual (E1)
-------------------
O registro guarda `symbol`/`candle_ts`/`candidate_id` para que
`long_gate_report.py` calcule offline a variante E1 (bloquear só LONG
contra-tendência, EMA50 H1) sem interferir em A nem em B.
"""
import json
import logging
import os
import time

logger = logging.getLogger(__name__)

# None => derivado do livro (k11_trades.json), mesmo padrão de `c2_shadow`:
# assim os testes apontam para tmp e não poluem o diretório do bot.
ARQUIVO_LOG = None

MOTIVO_PREFIXO = "LONG_GATE_E2"
MOTIVO_DETALHE = (
    "hipotese E2 auditoria 15/10/2026: LONG PF 0,576/-36,29R vs "
    "SHORT PF 1,728/+30,30R (livro 199 fechados)"
)


# --------------------------------------------------------------------------- #
# Configuração
# --------------------------------------------------------------------------- #
def ativo() -> bool:
    """Lê `LONG_GATE_ATIVO`. Ausente/inválido/exceção => False (produção)."""
    try:
        import config
        return bool(getattr(config, "LONG_GATE_ATIVO", False))
    except Exception as e:  # pragma: no cover - defesa de produção
        logger.warning(f"long_gate: config indisponível ({e}) — gate DESLIGADO")
        return False


def parse_flag(valor) -> bool:
    """Mesmo contrato de `config.py`: qualquer coisa fora da lista => False."""
    if isinstance(valor, bool):
        return valor
    return str(valor or "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------- #
# Avaliação pura
# --------------------------------------------------------------------------- #
def eh_long(sinal: dict) -> bool:
    return str((sinal or {}).get("direcao") or "").upper() == "LONG"


def motivo_bloqueio(sinal: dict, ativo_override=None):
    """Retorna o motivo de bloqueio ou None.

    `ativo_override` torna a função pura/determinística para testes; quando
    omitido, a flag é lida do ambiente via `ativo()`.
    """
    ligado = ativo() if ativo_override is None else bool(ativo_override)
    if not ligado:
        return None
    if not eh_long(sinal):
        return None
    return f"{MOTIVO_PREFIXO}: {MOTIVO_DETALHE}"


# --------------------------------------------------------------------------- #
# Identidade / deduplicação
# --------------------------------------------------------------------------- #
def chave_de(sinal: dict) -> str:
    """Mesma fórmula de `runner._sinal_uid` (sem importar runner -> sem ciclo).

    `{symbol}_{direcao}_{timeframe}@{candle_ts}` — identidade do EVENTO de
    sinal: o mesmo candle nunca vira duas linhas, mesmo após reinício.
    """
    sinal = sinal or {}
    try:
        chave = f"{sinal.get('symbol')}_{sinal.get('direcao')}_{sinal.get('timeframe')}"
    except Exception:
        chave = "?"
    ts = sinal.get("candle_ts")
    try:
        ts_txt = str(int(float(ts)))
    except (TypeError, ValueError):
        ts_txt = "n/a"
    return f"{chave}@{ts_txt}"


def candidate_id(sinal: dict) -> str:
    """Chave de junção com `shadow_tracker` (outcome simulado = contrapfactual
    da variante A). Reaproveita a fórmula oficial; fallback local se o
    módulo não estiver importável."""
    try:
        import shadow_tracker
        return shadow_tracker._gerar_candidate_id(sinal or {})
    except Exception:
        s = (sinal or {})
        sym = str(s.get("symbol") or "?").replace("/USDT:USDT", "").replace("/USDT", "")
        tf = str(s.get("timeframe") or "?")
        direcao = str(s.get("direcao") or "?")
        try:
            ts_int = int(float(s.get("candle_ts")))
        except (TypeError, ValueError):
            ts_int = 0
        return f"K11-{sym}-{tf}-{direcao}-{ts_int}"


# --------------------------------------------------------------------------- #
# Persistência (idempotente, atômica, nunca lança)
# --------------------------------------------------------------------------- #
def arquivo_log() -> str:
    if ARQUIVO_LOG:
        return ARQUIVO_LOG
    import trade_tracker
    base = os.path.dirname(os.path.abspath(trade_tracker.ARQUIVO)) or "."
    return os.path.join(base, "k11_long_gate_log.json")


def _carregar() -> list:
    caminho = arquivo_log()
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
            return dados if isinstance(dados, list) else []
        except Exception as e:
            logger.warning(f"long_gate: {caminho} ilegível ({e}) — recriando")
    return []


def _salvar(eventos: list) -> None:
    caminho = arquivo_log()
    pasta = os.path.dirname(caminho) or "."
    os.makedirs(pasta, exist_ok=True)
    tmp = f"{caminho}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(eventos, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)


def registrar_bloqueio(sinal: dict, motivo: str, contexto: str,
                       passaria_sem_e2=None) -> bool:
    """Registra um LONG bloqueado. Idempotente por `chave_de`.

    Retorna True se um evento NOVO foi gravado, False se já existia.
    Nunca lança exceção: falha de I/O vira warning e o fluxo segue
    (o bloqueio em si não depende do log).
    """
    try:
        eventos = _carregar()
        chave = chave_de(sinal)
        if any(e.get("chave") == chave for e in eventos):
            return False
        evento = {
            "chave": chave,
            "ts": time.time(),
            "contexto": contexto,
            "motivo": motivo,
            "symbol": (sinal or {}).get("symbol"),
            "direcao": (sinal or {}).get("direcao"),
            "timeframe": (sinal or {}).get("timeframe"),
            "candle_ts": (sinal or {}).get("candle_ts"),
            "candidate_id": candidate_id(sinal),
            "setup": (sinal or {}).get("setup"),
            "score": (sinal or {}).get("score"),
            "entry_quality": (sinal or {}).get("entry_quality"),
            "rr": (sinal or {}).get("rr"),
            "rvol": (sinal or {}).get("rvol"),
            "entrada": (sinal or {}).get("entrada"),
            "stop": (sinal or {}).get("stop"),
            "tp1": (sinal or {}).get("tp1"),
            "tp2": (sinal or {}).get("tp2"),
            "risco_pct_aplicado": (sinal or {}).get("risco_pct_aplicado"),
            # Contrapfactual: este LONG teria sido EMITIDO sem o gate E2?
            # (True = era um sinal real; False = cairia em outro gate mesmo assim)
            "passaria_sem_e2": passaria_sem_e2,
            "gate": "E2",
        }
        eventos.append(evento)
        _salvar(eventos)
        return True
    except Exception as e:  # pragma: no cover - defesa de produção
        logger.warning(f"long_gate: falha ao registrar bloqueio: {e}")
        return False


def carregar_eventos() -> list:
    """Leitura segura para o relatório (nunca lança)."""
    try:
        return _carregar()
    except Exception as e:  # pragma: no cover
        logger.warning(f"long_gate: falha ao ler log: {e}")
        return []
