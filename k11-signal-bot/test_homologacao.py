"""Homologacao: processos e repositorios git reais, locais."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

import gatilho_senior as g
import livro
import trade_tracker as tt
from test_gatilho_senior import serie
from test_aprovacao_operacional import sinal

AQUI = Path(__file__).parent

FILHO = """
import sys, time, trade_tracker as tt
from test_aprovacao_operacional import sinal
tt.ARQUIVO = sys.argv[1]; tt._registrar_sombra_c2 = lambda e: None
while time.time() < float(sys.argv[3]): pass
try: print(tt.registrar(sinal(symbol=sys.argv[2] + "/USDT:USDT", sinal_uid=sys.argv[2])))
except tt.SinalDuplicado: print("dup")
"""


def processos(arquivo, ativos):
    inicio = str(time.time() + 3)
    ps = [subprocess.Popen([sys.executable, "-c", FILHO, str(arquivo), a, inicio], cwd=AQUI,
                           stdout=subprocess.PIPE, text=True) for a in ativos]
    saidas = [p.communicate(timeout=60)[0].strip() for p in ps]
    assert all(p.returncode == 0 for p in ps), saidas
    return saidas


def ids(arquivo):
    return [t["id"] for t in json.loads(Path(arquivo).read_text(encoding="utf-8"))]


def test_concorrencia_ids_unicos_sem_perda(tmp_path):
    a = tmp_path / "t.json"
    processos(a, [f"A{i}" for i in range(8)])
    assert sorted(ids(a)) == list(range(1, 9))


def test_concorrencia_mesmo_evento_uma_vez(tmp_path):
    a = tmp_path / "t.json"
    saidas = processos(a, ["FF"] * 8)
    assert ids(a) == [1] and sorted(saidas) == ["1"] + ["dup"] * 7


def test_reinicio_nao_repete(tmp_path):
    a = tmp_path / "t.json"
    assert processos(a, ["FF"]) == ["1"]
    assert processos(a, ["FF"]) == ["dup"] and ids(a) == [1]


def test_gravacao_antiga_nao_apaga_nem_desfaz(tmp_path):
    a = str(tmp_path / "t.json")
    livro.gravar(a, [{"id": 1, "resultado": "ABERTO", "stop": 1}])
    velho = livro.ler(a)                      # leitor lento
    outro = livro.ler(a)
    outro[0]["resultado"] = "TP2"
    outro.append({"id": 2})
    livro.gravar(a, outro)
    velho[0]["stop"] = 2
    livro.gravar(a, velho)
    assert livro.ler(a) == [{"id": 1, "resultado": "TP2", "stop": 2}, {"id": 2}]


@pytest.mark.parametrize("conteudo", ["", "{quebrado", "{}", "[1]", '[{"id":1},{"id":1}]'])
def test_corrompido_para_e_preserva(tmp_path, conteudo):
    copia = tmp_path / "bot"
    shutil.copytree(AQUI, copia, ignore=shutil.ignore_patterns("__pycache__", "*.lock"))
    a = copia / "k11_trades.json"
    a.write_text(conteudo, encoding="utf-8")
    env = {**os.environ, "K12_EMISSOR": "true", "BOT_TOKEN": "", "ALLOWED_CHAT_IDS": ""}
    r = subprocess.run([sys.executable, "runner.py"], cwd=copia, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, r.stderr[-500:]
    assert a.read_text(encoding="utf-8") == conteudo


def test_instancia_nao_emissora_nao_faz_nada(monkeypatch):
    import asyncio, config, runner
    monkeypatch.setattr(config, "K12_EMISSOR", False)
    monkeypatch.setattr(livro, "ler", lambda c: pytest.fail("nao devia ler"))
    asyncio.run(runner.main())


def git(pasta, *a):
    return subprocess.run(["git", "-C", str(pasta), *a], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def dois_clones(tmp_path, monkeypatch):
    origem = tmp_path / "origem.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origem)], check=True)
    clones = []
    for nome in ("a", "b"):
        c = tmp_path / nome
        subprocess.run(["git", "clone", "-q", str(origem), str(c)], check=True, capture_output=True)
        git(c, "config", "user.email", "t@t")
        git(c, "config", "user.name", "t")
        if nome == "a":
            (c / "k11_trades.json").write_text("[]", encoding="utf-8")
            git(c, "add", "-A")
            git(c, "commit", "-qm", "base")
            git(c, "push", "-q", "origin", "HEAD:master")
        else:
            git(c, "checkout", "-q", "master")
        clones.append(c)
    monkeypatch.setenv("K12_PERSISTIR_GIT", "true")
    monkeypatch.setattr(tt, "_registrar_sombra_c2", lambda e: None)
    return clones, origem


def test_registro_chega_ao_remoto_e_segundo_emissor_e_barrado(dois_clones, monkeypatch):
    (a, b), origem = dois_clones
    monkeypatch.setattr(tt, "ARQUIVO", str(a / "k11_trades.json"))
    assert tt.registrar(sinal()) == 1
    assert '"FF"' in git(origem, "show", "master:k11_trades.json")
    monkeypatch.setattr(tt, "ARQUIVO", str(b / "k11_trades.json"))   # copia desatualizada
    with pytest.raises(livro.FalhaPersistencia):
        tt.registrar(sinal())
    assert (b / "k11_trades.json").read_text(encoding="utf-8") == "[]"
    assert len(json.loads(git(origem, "show", "master:k11_trades.json"))) == 1


def test_sem_github_nao_registra(dois_clones, monkeypatch):
    (a, _), origem = dois_clones
    shutil.rmtree(origem)
    monkeypatch.setattr(tt, "ARQUIVO", str(a / "k11_trades.json"))
    with pytest.raises(livro.FalhaPersistencia):
        tt.registrar(sinal())
    assert (a / "k11_trades.json").read_text(encoding="utf-8") == "[]"


@pytest.mark.parametrize("velas,passa", [(3, True), (4, False)])
def test_limite_do_cruzamento(velas, passa):
    df = serie()
    df.loc[36, ["low", "close", "volume"]] = [100.0, 101.0, 10.0]
    df.loc[34, ["low", "close", "volume"]] = [98.0, 100.5, 20.0]
    df["ema10"] = 99.0
    df.loc[39 - velas:, "ema10"] = 100.4
    ok, texto = g.avaliar(df, "LONG")
    assert ok is passa, texto


@pytest.mark.parametrize("horas,bloqueia", [(3.99, True), (4.01, False)])
def test_limite_de_4_horas(horas, bloqueia):
    t = [{"id": 1, "symbol": "FF", "direcao": "LONG", "resultado": "STOP", "entrada_ts": 1000.0}]
    assert bool(tt._motivo_duplicado(sinal(sinal_uid="z"), t, 1000 + horas * 3600)) is bloqueia


def test_btc_sem_dados_validos_bloqueia():
    agora = 1_000_000.0
    def btc(n=60, idade=5 * 3600, **troca):
        df = pd.DataFrame({"ts": [pd.Timestamp(agora - idade, unit="s")] * n, "close": [10.0] * n,
                           "ema21": [10.0] * n, "ema50": [10.0] * n, "macd_hist": [0.0] * n})
        for k, v in troca.items():
            df.loc[n - 1, k] = v
        return df
    assert g.veto_btc(btc(), "LONG", agora) is None
    for ruim in (btc(n=1), btc(n=10), btc(idade=20 * 3600), btc(close=float("nan")), pd.DataFrame(), None):
        assert g.veto_btc(ruim, "LONG", agora) == "BTC sem dados validos"


def test_arquivo_ausente_ou_encolhido_para(dois_clones):
    (a, _), _ = dois_clones
    arq = a / "k11_trades.json"
    arq.write_text('[{"id": 1}]', encoding="utf-8")
    git(a, "commit", "-qam", "um")
    livro.conferir(str(arq))
    for ruim in ("[]", None):
        arq.write_text(ruim) if ruim else arq.unlink()
        with pytest.raises(livro.LivroCorrompido):
            livro.conferir(str(arq))


def test_push_que_chegou_mas_deu_erro_nao_desfaz(dois_clones, monkeypatch):
    (a, _), origem = dois_clones
    real = livro._git

    def falha_depois(pasta, *args, ok=(0,)):
        r = real(pasta, *args, ok=ok)
        if args[0] == "push":
            raise subprocess.TimeoutExpired("git", 1)
        return r

    monkeypatch.setattr(livro, "_git", falha_depois)
    monkeypatch.setattr(tt, "ARQUIVO", str(a / "k11_trades.json"))
    assert tt.registrar(sinal()) == 1
    assert ids(a / "k11_trades.json") == [1]


def test_falha_de_rede_passageira_e_repetida(dois_clones, monkeypatch):
    (a, _), _ = dois_clones
    real, falhas = livro._git, [1]

    def rede(pasta, *args, ok=(0,)):
        if args[0] == "fetch" and falhas:
            falhas.pop()
            raise livro.FalhaPersistencia("rede")
        return real(pasta, *args, ok=ok)

    monkeypatch.setattr(livro, "_git", rede)
    monkeypatch.setattr(livro.time, "sleep", lambda s: None)
    monkeypatch.setattr(tt, "ARQUIVO", str(a / "k11_trades.json"))
    assert tt.registrar(sinal()) == 1
