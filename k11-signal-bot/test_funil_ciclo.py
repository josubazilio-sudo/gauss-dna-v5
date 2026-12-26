import funil_ciclo


def test_conta_por_etapa_e_grava(tmp_path):
    resultados = [
        {"aprovado": False, "motivos_rejeicao": ["RR 1.5 < 2.0"]},
        {"aprovado": True, "timing_class": "LATE"},
        {"aprovado": True, "timing_class": "GOOD", "modo_motivos": ["SESSAO 16-19 UTC"]},
    ]
    arquivo = tmp_path / "f.ndjson"
    funil_ciclo.gravar(resultados, [], 0, str(arquivo))
    r = funil_ciclo.resumir(resultados, [], 0)
    assert r["motor"] == {"RR N < N": 1}
    assert r["timing"] == {"LATE": 1}
    assert r["aprovados_motor"] == 2
    assert len(arquivo.read_text(encoding="utf-8").splitlines()) == 1
