"""Testes dos atalhos de voz. Rode com:  python -m pytest tests  (ou python tests/test_intents.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sexta.intents import dividir_pedidos, interpretar  # noqa: E402
from sexta.skills.basicas import calcular, dias_ate  # noqa: E402
from sexta.skills.produtividade import parse_duracao, parse_quando  # noqa: E402

CASOS = {
    "toca Henrique e Juliano": "tocar_musica",
    "timer de 10 minutos para a pizza": "criar_timer",
    "me lembra de ligar pro cliente em 30 minutos": "criar_lembrete",
    "vai chover hoje?": "previsao_tempo",
    "quanto está o dólar?": "cotacao_moeda",
    "quanto é 15% de 230": "calcular",
    "notícias de hoje": "noticias",
    "anota que preciso comprar café": "adicionar_tarefa",
    "anota que a reunião mudou": "anotar",
    "procura o arquivo relatório": "procurar_arquivo",
    "organiza minha área de trabalho": "organizar_area_de_trabalho",
    "modo estudo": "modo_foco",
    "como está meu PC?": "status_pc",
    "desliga o PC em 30 minutos": "desligar_pc",
    "gera uma senha de 20": "gerar_senha",
    "copia meu pix": "copiar_pix",
    "cara ou coroa": "cara_ou_coroa",
    "conta uma piada": "contar_piada",
    "quantos dias faltam pro Natal?": "dias_ate",
    "abre o chrome": "abrir",
    "que horas são": "hora_atual",
    "abaixa o volume": "volume",
    "próxima música": "controle_midia",
    "abre o claude e faz um site pra mim": "delegar_programador",
    "bebi um copo de água": "beber_agua",
    "me acorda amanhã às 7": "criar_lembrete",
    "toca uma música no Spotify": "controle_midia",
    "pode dar play na música": "controle_midia",
    "dá play no spotify": "controle_midia",
    "pausa a música": "controle_midia",
    "que música é essa?": "musica_atual",
}


def test_intents():
    for frase, esperado in CASOS.items():
        r = interpretar(frase)
        assert r and r[0] == esperado, f"{frase!r} -> {r}"


def test_args():
    assert interpretar("timer de 10 minutos para a pizza") == ("criar_timer", {"segundos": 600, "nome": "pizza"})
    nome, args = interpretar("me lembra de ligar pro cliente em 30 minutos")
    assert args["texto"] == "ligar pro cliente" and "30 minutos" in args["quando"]
    assert interpretar("gera uma senha de 20")[1] == {"tamanho": 20}
    assert interpretar("desliga o PC em 30 minutos")[1] == {"acao": "desligar", "minutos": 30}
    assert interpretar("toca Henrique e Juliano")[1]["busca"] == "henrique e juliano"


def test_utils():
    assert calcular("15% de 230") == "Dá 34,50."
    assert calcular("2 mais 2") == "Dá 4."
    assert parse_duracao("1 hora e meia") == 5400
    assert parse_quando("às 15h30").hour == 15
    assert "Natal" in dias_ate("Natal") or "natal" in dias_ate("Natal")


def test_dividir():
    assert dividir_pedidos("toca Spotify e dá uma verificada no PC") == ["toca Spotify", "dá uma verificada no PC"]
    assert dividir_pedidos("toca Henrique e Juliano") == ["toca Henrique e Juliano"]


if __name__ == "__main__":
    for f in (test_intents, test_args, test_utils, test_dividir):
        f()
    print("todos os testes passaram")
