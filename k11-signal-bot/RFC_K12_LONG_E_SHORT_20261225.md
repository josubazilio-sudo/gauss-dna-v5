# RFC K12: reativar LONG e SHORT (25/12/2026)

**Objetivo e motivacao:** pedido do usuario: receber LONG e SHORT, em 30m e 1h.
**Arquivos:** .github/workflows/k12.yml e config.py (K12_SOMENTE_LONG_30M=false).
**Impacto:** voltam SHORT, 1h, APEX e cartoes de reversao. Gates inalterados.
**Riscos:** SHORT no ledger: 43 fechados, 7% de acerto, -32,3R. Sem validacao nova.
**Implementacao:** somente a flag.
**Rollback:** K12_SOMENTE_LONG_30M=true no k12.yml e reiniciar o workflow.
**Aceitacao:** cartoes SHORT/1h voltam apos reiniciar; reavaliar com 50 fechados.
