"""Registra por ciclo quantos candidatos cada filtro barrou (so observacao)."""
import json
import os
import re
import time
from collections import Counter

ARQUIVO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "k11_funil.ndjson")
MAX_LINHAS = 500


def _chave(motivo) -> str:
    return re.sub(r"-?\d+(\.\d+)?", "N", str(motivo))[:90]


def resumir(resultados, rejeitados_selector, enviados) -> dict:
    etapas = {nome: Counter() for nome in
              ("motor", "timing", "selector", "validador", "operavel", "emissao", "repeticao")}
    aprovados = 0
    for r in resultados:
        if not r.get("aprovado"):
            etapas["motor"].update(map(_chave, r.get("motivos_rejeicao") or ["sem motivo"]))
            continue
        aprovados += 1
        if r.get("timing_class") not in (None, "EARLY", "GOOD"):
            etapas["timing"][r["timing_class"]] += 1
        if r.get("block_reason"):
            etapas["validador"][_chave(r["block_reason"])] += 1
        etapas["operavel"].update(map(_chave, r.get("modo_motivos") or []))
        etapas["emissao"].update(map(_chave, r.get("final_gate_motivos") or []))
        if r.get("repetido"):
            etapas["repeticao"][r["repetido"]] += 1
    etapas["selector"].update(_chave(x.get("motivo")) for x in rejeitados_selector)
    return {"ts": int(time.time()), "analisados": len(resultados),
            "aprovados_motor": aprovados, "enviados": enviados,
            **{k: dict(v.most_common(12)) for k, v in etapas.items() if v}}


def gravar(resultados, rejeitados_selector, enviados, arquivo=ARQUIVO) -> None:
    linhas = []
    if os.path.exists(arquivo):
        with open(arquivo, encoding="utf-8") as f:
            linhas = f.readlines()[-(MAX_LINHAS - 1):]
    resumo = resumir(resultados, rejeitados_selector, enviados)
    linhas.append(json.dumps(resumo, ensure_ascii=False) + "\n")
    with open(arquivo, "w", encoding="utf-8") as f:
        f.writelines(linhas)
