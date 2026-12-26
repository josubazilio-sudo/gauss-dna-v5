"""Testes do perfil K12_SOMENTE_LONG_30M (RFC 25/12/2026).

Corte empirico no ledger real de producao: SHORT e LONG 1h sao negativos;
LONG 30m do fluxo normal e o unico corte positivo. Estes testes garantem
que o perfil (ligado por padrao) so deixa emitir LONG 30m nao-APEX e que
o rollback por flag desligada restaura o comportamento anterior.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from final_emission_gate import perfil_permite_sinal
import runner


def _sinal(direcao="LONG", tf="30m", **extra):
    s = {
        "symbol": "TESTE/USDT:USDT",
        "direcao": direcao,
        "timeframe": tf,
        "score": 90,
    }
    s.update(extra)
    return s


def test_perfil_desligado_nao_filtra():
    for s in (
        _sinal("LONG", "30m"),
        _sinal("SHORT", "1h"),
        _sinal("SHORT", "30m"),
        _sinal("LONG", "30m", is_apex=True),
    ):
        ok, motivo = perfil_permite_sinal(s, False)
        assert ok and motivo == ""


def test_perfil_ligado_permite_long_30m():
    ok, motivo = perfil_permite_sinal(_sinal("LONG", "30m"), True)
    assert ok and motivo == ""


def test_perfil_ligado_bloqueia_short():
    for tf in ("30m", "1h"):
        ok, motivo = perfil_permite_sinal(_sinal("SHORT", tf), True)
        assert not ok and "SHORT" in motivo


def test_perfil_ligado_bloqueia_long_1h():
    ok, motivo = perfil_permite_sinal(_sinal("LONG", "1h"), True)
    assert not ok and "1h" in motivo


def test_perfil_ligado_bloqueia_apex():
    ok, motivo = perfil_permite_sinal(_sinal("LONG", "30m", is_apex=True), True)
    assert not ok and "APEX" in motivo


def test_perfil_ligado_bloqueia_direcao_ausente_ou_invalida():
    assert not perfil_permite_sinal({"timeframe": "30m"}, True)[0]
    assert not perfil_permite_sinal(_sinal("", "30m"), True)[0]
    assert not perfil_permite_sinal(_sinal("NEUTRO", "30m"), True)[0]


def test_perfil_ligado_bloqueia_timeframe_ausente():
    assert not perfil_permite_sinal(_sinal("LONG", ""), True)[0]


def test_flag_default_desligada_no_config():
    from config import K12_SOMENTE_LONG_30M
    assert K12_SOMENTE_LONG_30M is False


def test_filtrar_perfil_separa_por_direcao_tf_e_apex():
    lista = [
        _sinal("LONG", "30m", symbol="A"),
        _sinal("SHORT", "30m", symbol="B"),
        _sinal("LONG", "1h", symbol="C"),
        _sinal("LONG", "30m", symbol="D", is_apex=True),
        _sinal("LONG", "30m", symbol="E"),
    ]
    permitidos, bloqueados = runner._filtrar_perfil(lista, True)
    assert [s["symbol"] for s in permitidos] == ["A", "E"]
    assert [s["symbol"] for s in bloqueados] == ["B", "C", "D"]
    assert all(s.get("perfil_motivo") for s in bloqueados)
    assert all("perfil_motivo" not in s for s in permitidos)


def test_filtrar_perfil_desligado_devolve_tudo():
    lista = [
        _sinal("SHORT", "1h", symbol="B"),
        _sinal("LONG", "30m", symbol="A", is_apex=True),
    ]
    permitidos, bloqueados = runner._filtrar_perfil(lista, False)
    assert [s["symbol"] for s in permitidos] == ["B", "A"]
    assert bloqueados == []
    assert all("perfil_motivo" not in s for s in permitidos)
    assert permitidos[0] is lista[0] and permitidos[1] is lista[1]


def test_short_early_nao_envia_com_perfil_ligado():
    alertas = ["⚠️ K12 SHORT EARLY"]
    assert runner._alertas_early_para_envio(alertas, False) == []
    assert runner._alertas_early_para_envio(alertas, True) == alertas
