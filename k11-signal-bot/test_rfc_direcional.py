import config
import final_emission_gate as gate
from k10_engine import _bos_recente_valido, _captura_liquidez, _rompeu


def test_rompimento_de_baixa_nao_sustenta_long():
    assert not _rompeu(90, 110, 95, "LONG")
    assert _rompeu(90, 110, 95, "SHORT")


def test_toque_sem_atravessar_nao_e_captura():
    assert not _captura_liquidez(100.05, 105, 102, 100, 110, "LONG")
    assert _captura_liquidez(99.5, 105, 102, 100, 110, "LONG")


def test_captura_exige_fechamento_de_volta():
    assert not _captura_liquidez(99, 105, 99.5, 100, 110, "LONG")
    assert not _captura_liquidez(95, 111, 110.5, 100, 110, "SHORT")


def test_bos_anulado_por_rompimento_contrario_mais_novo():
    assert not _bos_recente_valido(idade=5, idade_contraria=2)
    assert _bos_recente_valido(idade=2, idade_contraria=5)
    assert not _bos_recente_valido(idade=99, idade_contraria=99)


def test_gatilho_exigido_por_padrao(monkeypatch):
    assert config.GATILHO_SENIOR_EXIGIR
    monkeypatch.setattr(gate, "validar_emissao", lambda s: (True, [], {}))
    monkeypatch.setattr("gatilho_senior.registrar", lambda s: None)
    assert gate.bloquear_emissao({"direcao": "LONG", "gatilho_ok": False}, "t")
