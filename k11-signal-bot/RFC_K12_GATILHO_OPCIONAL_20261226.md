# RFC K12: gatilho senior volta a ser opcional (26/12/2026)

**Objetivo e motivacao:** pedido do usuario: voltar a emitir sinais como antes.
**Arquivos:** config.py (padrao de GATILHO_SENIOR_EXIGIR passa a False).
**Impacto:** o gatilho so marca o cartao; os demais gates seguem. A captura continua nao obrigatoria.
**Riscos:** ledger de 22 a 26/12 negativo em R liquido; sem backtest.
**Rollback:** GATILHO_SENIOR_EXIGIR=true.
**Aceitacao:** 50 trades em simulacao, separando "ENTRADA SENIOR" de "fora da sequencia".
