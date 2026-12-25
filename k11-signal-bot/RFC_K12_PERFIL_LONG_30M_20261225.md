# RFC K12_PERFIL_LONG_30M — 25/12/2026

## Objetivo
Corrigir a emissão de sinais contraditórios/negativos do K12 em produção
(GitHub Actions, `origin/master`): o bot emite LONG e SHORT no mesmo dia e o
SHORT histórico tem expectativa fortemente negativa, gerando a percepção de
"quando dá venda é compra".

## Motivação — evidência no ledger real de produção (66 trades fechados)
| Corte | N | WR | Soma R | Média R | PF |
|---|---:|---:|---:|---:|---:|
| TODOS | 66 | 18,2% | −19,50R | −0,295R | 0,60 |
| SHORT (30m+1h) | 31 | 9,7% | −20,15R | −0,650R | 0,23 |
| LONG 1h | 17 | 17,6% | −5,00R | −0,294R | 0,62 |
| **LONG 30m** | **18** | **33,3%** | **+5,66R** | **+0,314R** | **1,56** |
| LONG 30m sem APEX | 13 | 38,5% | +7,25R | +0,558R | 2,20 |
| LONG 30m APEX | 5 | 20,0% | −1,59R | −0,318R | 0,60 |

Causas estruturais do problema:
1. `runner.py` envia até 3 sinais por ciclo (`aprovados[:3]`), misturando
   LONG e SHORT no mesmo lote (ex.: 24/12 — 12 LONG e 9 SHORT no dia).
2. SHORT é habilitado no motor antigo (`k10_engine.py`) sem o filtro espelho
   do LONG (`macd_declining`) — entra com histograma já virando para cima.
3. `structure_watcher` emite cartão SHORT de "REVERSÃO ESTRUTURAL" logo após
   um LONG bater stop (perto do fundo do movimento).
4. Cards APEX (todos 30m) têm PF 0,60 no corte LONG 30m e 0,85 no LONG total.

## Escopo (mínimo)
- `k11-signal-bot/config.py`: nova flag `K12_SOMENTE_LONG_30M` (default
  **True** para valer no job em execução; rollback = `false` no `.env`/workflow).
- `k11-signal-bot/final_emission_gate.py`: função pura `perfil_permite_sinal`
  — com perfil ativo só permite `direcao=LONG`, `timeframe=30m`, `is_apex`
  falso. Não altera `validar_emissao` nem thresholds.
- `k11-signal-bot/runner.py`:
  - filtra `aprovados` antes do TradingView, loop normal e APEX
    (`_filtrar_perfil`), mas **depois** do scan e do shadow (observação
    continua íntegra em `todos_resultados`/shadow);
  - bloqueia cards APEX quando perfil ativo;
  - bloqueia cartões SHORT do `structure_watcher` (avisos `aviso_apenas`
    continuam saindo);
  - `SHORT_EARLY` não envia alerta quando perfil ativo.
- `.github/workflows/k12.yml`: declara `K12_SOMENTE_LONG_30M: "true"`.
- Novo teste `test_k12_perfil_long30m.py`.

## Fora de escopo
- Não altera `k10_engine.py`, `modo_operavel.py`, `final_selector.py`,
  `structure_watcher.py`, `short_early_engine.py`, thresholds, pesos, RR,
  risco, nem o worktree `k12-direcional` (validação REPROVADA).
- Não apaga nem altera histórico (`k11_trades.json`) nem posições abertas.

## Riscos
- Amostra LONG 30m é pequena (18 trades; 13 sem APEX) — pode haver
  overfitting; mitigação: flag de rollback imediata e shadow mantido.
- Frequência de sinais cai bastante (aprox. 1 a cada 1–2 dias); o diagnóstico
  "SEM SINAL" continua sendo enviado a cada 30 min quando vazio.
- Job em execução: precisa pegar o novo código (rebase do estado ou novo run).

## Plano de rollback
`K12_SOMENTE_LONG_30M=false` no workflow (ou `.env` local/VPS) restaura o
comportamento anterior sem mudar código. Alternativa: revert do commit.

## Critérios de aceitação
- [x] `perfil_permite_sinal(True)` permite só LONG 30m não-APEX.
- [x] `perfil_permite_sinal(False)` não filtra nada.
- [ ] Em produção: nenhum cartão SHORT/1h/APEX novo; apenas LONG 30m.
- [ ] Após 2–4 semanas: reavaliar ledger (WR/PF/expectativa LONG 30m).

## Fases (CLAUDE.md)
- **Implementação**: concluída no escopo acima.
- **Testes unitários**: `pytest test_k12_perfil_long30m.py` → 11 passed.
- **Integração**: pytest combinado (perfil + safety gates + shadow) → 24 passed;
  rollback por env validado (`K12_SOMENTE_LONG_30M=false` → False).
- **Auditoria**: função pura, sem caminho de exceção silenciosa novo; filtro
  aplicado antes de qualquer `registrar()`/`enviar()`; shadow intacto.
- **Homologação**: validação em produção após deploy pelo GitHub Actions
  (checar logs `K12 PERFIL LONG_30M` e ausência de SHORT/1h/APEX).
- **Paper trading**: monitorar os próximos ciclos em produção (o ledger é o
  próprio histórico; posições abertas antigas seguem gestão normal).
