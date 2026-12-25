# RFC K12: checkout atualizado e registro do Gatilho Senior (25/12/2026)

## 1. Sinais repetidos

**Objetivo:** cada execucao do k12.yml comecar pelo estado atual do master.
**Motivacao:** em 25/12 GRIFFAIN e ESPORTS foram emitidos duas vezes. A execucao
criada as 10:52Z (commit be50faa) esperou na fila, baixou esse commit antigo ao
comecar e nao conhecia os trades salvos as 11:04Z e 11:09Z.
**Arquivos:** `.github/workflows/k12.yml` (`ref: master` no checkout).
**Impacto:** fim dessa causa de repeticao. Estrategia inalterada.
**Riscos:** vale so para execucoes criadas depois do envio.
**Rollback:** remover a linha `ref: master`.
**Aceitacao:** depois do proximo reinicio, nenhum `sinal_uid` repetido.

## 2. Gatilho Senior (registro posterior do commit 5266e12)

Enviado antes deste RFC, a pedido do usuario.
**Objetivo:** marcar no cartao se a entrada cumpre captura de liquidez, cruzamento
EMA10/21, MACD, EMA50, volume e veto do BTC H4; selo "K12 SENIOR v1".
**Arquivos:** gatilho_senior.py, config.py, final_emission_gate.py, formatter.py,
apex_formatter.py, k10_engine.py, k12.yml.
**Impacto:** com `GATILHO_SENIOR_EXIGIR=false` (padrao) nada e bloqueado.
**Riscos:** regras sem backtest.
**Rollback:** reverter o commit 5266e12.
**Testes:** 26 unitarios aprovados.
**Pendente:** integracao, auditoria, homologacao, paper trading e metricas.
