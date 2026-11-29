"""Habilidades básicas: hora, data, contas, senha, sorte, piadas."""
from __future__ import annotations

import ast
import math
import operator
import random
import re
import secrets
import string
from datetime import date, datetime

from .registry import P, skill

DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]


def fmt_num(x: float) -> str:
    if isinstance(x, float) and x.is_integer():
        x = int(x)
    if isinstance(x, int):
        return f"{x:,}".replace(",", ".")
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@skill("hora_atual", "Diz a hora atual.")
def hora_atual():
    agora = datetime.now()
    return f"São {agora.hour}h{agora.minute:02d}."


@skill("data_atual", "Diz a data de hoje e o dia da semana.")
def data_atual():
    hoje = date.today()
    return f"Hoje é {DIAS[hoje.weekday()]}, {hoje.day} de {MESES[hoje.month - 1]} de {hoje.year}."


DATAS_FIXAS = {
    "natal": (12, 25), "ano novo": (1, 1), "réveillon": (12, 31), "reveillon": (12, 31),
    "dia das crianças": (10, 12), "dia dos namorados": (6, 12), "halloween": (10, 31),
    "independência": (9, 7), "tiradentes": (4, 21), "finados": (11, 2),
}


@skill("dias_ate", "Conta quantos dias faltam para uma data ou feriado (ex.: natal, ano novo, 2027-03-10, 10/03).",
       {"alvo": P("string", "Nome do feriado ou data (AAAA-MM-DD ou DD/MM)")}, ["alvo"])
def dias_ate(alvo: str):
    hoje = date.today()
    a = alvo.lower().strip()
    destino = None
    for nome, (m, d) in DATAS_FIXAS.items():
        if nome in a:
            destino = date(hoje.year, m, d)
            if destino < hoje:
                destino = date(hoje.year + 1, m, d)
            break
    if destino is None:
        if m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", a):
            destino = date(int(m[1]), int(m[2]), int(m[3]))
        elif m := re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", a):
            ano = int(m[3]) if m[3] else hoje.year
            if ano < 100:
                ano += 2000
            destino = date(ano, int(m[2]), int(m[1]))
            if not m[3] and destino < hoje:
                destino = date(hoje.year + 1, int(m[2]), int(m[1]))
    if destino is None:
        return f"Não reconheci a data '{alvo}'."
    n = (destino - hoje).days
    if n == 0:
        return f"É hoje! {alvo.capitalize()}."
    return f"Faltam {n} dias para {alvo}." if n > 0 else f"{alvo.capitalize()} foi há {-n} dias."


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "raiz": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "log": math.log10, "ln": math.log, "abs": abs, "round": round}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 100:
            raise ValueError("expoente grande demais")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    if isinstance(node, ast.Name) and node.id in ("pi", "e"):
        return getattr(math, node.id)
    raise ValueError("expressão não permitida")


def normalizar_conta(expr: str) -> str:
    e = expr.lower().strip().rstrip("?").replace("quanto é", "").replace("quanto e", "").replace("calcula", "")
    e = re.sub(r"(\d+(?:[.,]\d+)?)\s*%\s*(?:de|do|da)\s*(\d+(?:[.,]\d+)?)", r"(\1/100*\2)", e)
    trocas = [(r"\bmais\b", "+"), (r"\bmenos\b", "-"), (r"\bvezes\b|\bx\b|×", "*"),
              (r"\bdividido por\b|\bsobre\b|÷", "/"), (r"\belevado a\b|\bna\b", "**"),
              (r"\bao quadrado\b", "**2"), (r"\bao cubo\b", "**3"),
              (r"raiz quadrada de\s*(\d+(?:[.,]\d+)?)", r"sqrt(\1)"), (r"raiz de\s*(\d+(?:[.,]\d+)?)", r"sqrt(\1)"),
              (r"\bpor cento\b", "/100")]
    for a, b in trocas:
        e = re.sub(a, b, e)
    e = re.sub(r"(\d),(\d)", r"\1.\2", e)
    return e.strip()


@skill("calcular", "Faz contas matemáticas. Aceita '15% de 230', '2 mais 2', 'raiz de 81', '3*(4+5)'.",
       {"expressao": P("string", "A conta a fazer")}, ["expressao"])
def calcular(expressao: str):
    e = normalizar_conta(expressao)
    try:
        r = _eval(ast.parse(e, mode="eval").body)
    except Exception:
        return f"Não consegui calcular '{expressao}'."
    if isinstance(r, float):
        r = round(r, 6)
    return f"Dá {fmt_num(r)}."


@skill("gerar_senha", "Gera uma senha forte e copia para a área de transferência.",
       {"tamanho": P("integer", "Quantidade de caracteres (padrão 16)")})
def gerar_senha(tamanho: int = 16):
    tamanho = max(6, min(int(tamanho or 16), 128))
    chars = string.ascii_letters + string.digits + "!@#$%&*?-_"
    while True:
        s = "".join(secrets.choice(chars) for _ in range(tamanho))
        if any(c.isdigit() for c in s) and any(c.isupper() for c in s) and any(not c.isalnum() for c in s):
            break
    try:
        import pyperclip
        pyperclip.copy(s)
        return f"Gerei uma senha de {tamanho} caracteres e copiei para a área de transferência."
    except Exception:
        return f"Sua senha: {s}"


@skill("cara_ou_coroa", "Joga uma moeda: cara ou coroa.")
def cara_ou_coroa():
    return random.choice(["Deu cara!", "Deu coroa!"])


@skill("rolar_dado", "Rola um dado.", {"lados": P("integer", "Número de lados (padrão 6)")})
def rolar_dado(lados: int = 6):
    return f"Tirou {random.randint(1, max(2, int(lados or 6)))}."


@skill("numero_aleatorio", "Sorteia um número entre mínimo e máximo.",
       {"minimo": P("integer", "mínimo"), "maximo": P("integer", "máximo")}, ["minimo", "maximo"])
def numero_aleatorio(minimo: int, maximo: int):
    a, b = sorted([int(minimo), int(maximo)])
    return f"Saiu o {random.randint(a, b)}."


PIADAS = [
    "Por que o computador foi ao médico? Porque estava com vírus.",
    "O que o zero disse para o oito? Belo cinto!",
    "Por que a planta não responde? Porque ela é muda.",
    "Qual é o café mais perigoso do mundo? O ex-presso.",
    "O que o pagodeiro foi fazer na igreja? Cantar pá God.",
    "Por que o livro de matemática se suicidou? Porque tinha muitos problemas.",
    "Qual o contrário de volátil? Vem cá, sobrinho.",
    "Sabe por que o Wi-Fi terminou o namoro? Faltou conexão.",
    "O que o tomate foi fazer no banco? Tirar extrato.",
    "Por que o esqueleto não brigou? Porque não tinha estômago para isso.",
]


@skill("contar_piada", "Conta uma piada.")
def contar_piada():
    return random.choice(PIADAS)
