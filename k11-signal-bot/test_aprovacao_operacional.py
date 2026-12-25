import json
import threading

import pytest

import final_emission_gate as f
import gatilho_senior as g
import livro
import trade_tracker as tt
from test_gatilho_senior import serie


def sinal(direcao="LONG", **extra):
    k = 1 if direcao == "LONG" else -1
    s = {"symbol": "FF/USDT:USDT", "direcao": direcao, "timeframe": "30m", "score": 100,
         "entrada": 100.0, "stop": 100 - 2*k, "tp1": 100 + 4*k, "tp2": 100 + 6*k,
         "capital": 200, "risco_pct_aplicado": 0.5, "risco_usdt": 1.0, "posicao": 50.0,
         "entry_quality": 90, "bos_ok": True, "sweep_ok": True, "tem_zona_institucional": True,
         "rvol": 2.0, "gatilho_ok": True, "sinal_uid": "FF_LONG_30m@1"}
    s.update(extra)
    return s


@pytest.fixture(autouse=True)
def arquivo(tmp_path, monkeypatch):
    p = tmp_path / "trades.json"
    monkeypatch.setattr(tt, "ARQUIVO", str(p))
    monkeypatch.setattr(tt, "_registrar_sombra_c2", lambda e: None)
    monkeypatch.setattr(g, "registrar", lambda s: None)
    return p


@pytest.mark.parametrize("direcao", ["LONG", "SHORT"])
def test_sinal_completo_passa(direcao):
    assert not f.bloquear_emissao(sinal(direcao), "t")


@pytest.mark.parametrize("campo,valor", [
    ("gatilho_ok", False), ("bos_ok", False), ("sweep_ok", False),
    ("tem_zona_institucional", False), ("risco_pct_aplicado", 3.0),
    ("tp1", 103.0), ("tp2", 105.0), ("contra_tendencia", True)])
def test_score_100_nao_compensa_gate(campo, valor):
    assert f.bloquear_emissao(sinal(**{campo: valor}), "t")


@pytest.mark.parametrize("col,i,valor,motivo", [
    ("low", 36, 100.0, "captura"), ("volume", 36, 10.0, "volume"),
    ("macd_hist", 39, -0.5, "MACD"), ("close", 39, 105.0, "esticado"),
    ("close", 39, 100.4, "EMA50"), ("ema10", 39, 99.0, "cruzou")])
def test_cada_condicao_isolada(col, i, valor, motivo):
    df = serie()
    df.loc[i, col] = valor
    ok, texto = g.avaliar(df, "LONG")
    assert not ok and motivo in texto, texto


def test_sequencia_temporal():
    cedo = serie()
    cedo.loc[32:, "ema10"] = 100.4            # cruzou antes da captura (vela 36)
    ok, texto = g.avaliar(cedo, "LONG")
    assert not ok and "atrasado" in texto, texto
    tarde = serie()
    tarde.loc[36, ["low", "close", "volume"]] = [100.0, 101.0, 10.0]
    tarde.loc[34, ["low", "close", "volume"]] = [98.0, 100.5, 20.0]
    tarde.loc[35:, "ema10"] = 100.4           # cruzou ha 4 velas
    ok, texto = g.avaliar(tarde, "LONG")
    assert not ok and "cruzamento atrasado" in texto, texto


def test_bos_contexto_e_btc():
    assert g.exigencias(True, "ok", True, True, None) == (True, "ok")
    for args in ((False, True, None), (True, False, None), (True, True, "BTC nao verificado")):
        assert not g.exigencias(True, "ok", *args)[0]


def test_duplicidade(arquivo):
    primeiro = tt.registrar(sinal())
    with pytest.raises(tt.SinalDuplicado):                        # reinicio / revarredura
        tt.registrar(sinal())
    assert primeiro == 1
    for outro in (sinal(timeframe="1h", sinal_uid="a"), sinal("SHORT", sinal_uid="b")):
        assert f.bloquear_emissao(outro, "t")                     # outro TF / direcao oposta
        with pytest.raises(tt.SinalDuplicado):
            tt.registrar(outro)
    assert len(json.loads(arquivo.read_text(encoding="utf-8"))) == 1


def test_execucao_simultanea(arquivo):
    def tentar(i):
        try:
            tt.registrar(sinal(sinal_uid=f"u{i}"))
        except tt.SinalDuplicado:
            pass
    ts = [threading.Thread(target=tentar, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(json.loads(arquivo.read_text(encoding="utf-8"))) == 1


def test_tracker_ilegivel_nao_apaga_historico(arquivo):
    arquivo.write_text("{quebrado", encoding="utf-8")
    assert f.bloquear_emissao(sinal(), "t")
    with pytest.raises(livro.LivroCorrompido):
        tt.registrar(sinal())
    assert arquivo.read_text(encoding="utf-8") == "{quebrado"


def test_modo_operavel_limita_risco():
    import modo_operavel as m
    assert max(m.RISCO_PREMIUM, m.RISCO_BOM, m.RISCO_ACEITAVEL, m.RISCO_MAX_ABSOLUTO) <= 0.75
    assert m.RISCO_ACEITAVEL == 0.5
