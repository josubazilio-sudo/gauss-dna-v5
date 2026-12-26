# RFC K12: captura de liquidez deixa de ser obrigatoria (26/12/2026)

**Objetivo e motivacao:** pedido do usuario: "nao precisa de captura". A entrada por continuacao nunca saia, pois a emissao ainda exigia Liquidity Sweep.
**Arquivos:** final_emission_gate.py, modo_operavel.py, test_sem_captura.py.
**Aprovacao:** alteracao de hard gate pedida pelo usuario.
**Mantido:** BOS/CHoCH, zona, EQ, RR, RVOL, timeframe, gatilho senior. LONG contra H1/H4 continua exigindo captura.
**Impacto:** mais candidatos passam; sem replay nem backtest.
**Rollback:** reverter o commit.
**Aceitacao:** 50 trades em simulacao, medindo continuacao em separado.
