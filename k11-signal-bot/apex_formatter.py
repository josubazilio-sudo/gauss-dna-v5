"""
K11 APEX — Formatador do card especial (SETUP PREMIUM).
Corpo operacional único do RFC_K12_CARTAO_OPERACIONAL_V2: mesmo conteúdo
de execução do cartão K12 (níveis, RR, risco, posição, decisão), com
cabeçalho próprio — o trade APEX é registrado pelo runner, portanto é
operável como qualquer outro sinal.
"""
from formatter import SELO, _leitura, corpo_operacional


def formatar_apex_cartao(sinal: dict, apex_info: dict) -> str:
    symbol = sinal["symbol"].replace("/USDT:USDT", "").replace("/USDT", "")
    direcao = sinal["direcao"]
    tf = sinal.get("timeframe", "30m")
    tipo = apex_info.get("apex_tipo", "—")
    dir_emoji = "🟢 LONG" if direcao == "LONG" else "🔴 SHORT"
    tipo_label = "TENDÊNCIA" if tipo == "TREND" else "REVERSÃO" if tipo == "REVERSAL" else tipo
    uid = sinal.get("sinal_uid")
    uid_line = f"ID: {uid}\n" if uid else ""
    return (
        f"{SELO}\n\n"
        f"🏆 {symbol}\n\n"
        f"🔥 K12 APEX — SETUP PREMIUM\n"
        f"🧭 {tipo_label}\n\n"
        f"{uid_line}"
        f"{dir_emoji} | {tf}\n\n"
        f"{corpo_operacional(sinal)}\n\n"
        f"{_leitura(sinal)}"
        f"✅ DECISÃO: OPERÁVEL\n\n"
        f"K12"
    )
