"""Atalhos rápidos: entende os pedidos mais comuns sem precisar da IA.

Assim a Sexta-feira responde na hora e funciona até no "modo simples".
Cada regra devolve (habilidade, argumentos) ou None.
"""
from __future__ import annotations

import re
from typing import Callable

from .skills.produtividade import parse_duracao

Regra = tuple[re.Pattern, Callable[[re.Match, str], tuple[str, dict] | None]]
REGRAS: list[Regra] = []


def r(padrao: str):
    def deco(fn):
        REGRAS.append((re.compile(padrao, re.I), fn))
        return fn
    return deco


# ordem importa: regras mais específicas primeiro
@r(r"\b(cancela|para|desativa)\w* (o |a )?(desligamento|desligar)")
def _(m, t): return "cancelar_desligamento", {}


@r(r"\b(desliga|reinicia|suspende|hiberna)\w*\b.*\b(pc|computador|máquina|maquina|notebook)\b")
def _(m, t):
    acao = "reiniciar" if "reinici" in t else "suspender" if ("suspend" in t or "hibern" in t) else "desligar"
    d = parse_duracao(t)
    return "desligar_pc", {"acao": acao, "minutos": int(d // 60) if d else 0}


@r(r"\bbloqueia\w* (a )?(tela|pc|computador)")
def _(m, t): return "bloquear_pc", {}


@r(r"\b(cancela|para|apaga)\w* (o |os )?(timer|timers|cronômetro)\s*(d[oa]s?\s+)?(?P<nome>.*)")
def _(m, t): return "cancelar_timer", {"nome": m["nome"].strip() or "todos"}


@r(r"\b(quanto falta|quanto tempo falta).*(timer|pizza|foco)?")
def _(m, t):
    return ("listar_timers", {}) if "timer" in t or "pizza" in t or len(t) < 40 else None


@r(r"\b(timer|cronômetro|cronometro|temporizador|contagem regressiva)\b")
def _(m, t):
    seg = parse_duracao(t)
    if not seg:
        return None
    nome = ""
    if mm := re.search(r"\b(?:para|pra|pro|da|do|de)\s+(?:a |o )?([a-zà-ú ]+?)\s*$", t):
        cand = mm[1].strip()
        if not re.search(r"minuto|hora|segundo", cand):
            nome = cand
    return "criar_timer", {"segundos": seg, "nome": nome}


@r(r"\b(me )?(lembra|lembre|avisa|avise|desperta|acorda)\w*\b")
def _(m, t):
    if re.search(r"\b(o que|quais).*\blembretes?\b", t):
        return "listar_lembretes", {}
    alarme = bool(re.search(r"\b(desperta|acorda|alarme)", t))
    mq = re.search(r"((?:em|daqui a|daqui)\s+[\w ,]+?(?:minutos?|horas?|segundos?)(?: e meia)?|"
                   r"(?:amanhã |amanha |hoje )?(?:às|as|ao)\s*[\w:]+(?:\s*(?:da tarde|da noite|da manhã|horas?))?|"
                   r"amanhã|amanha|\d{1,2}(?::|h)\d{0,2})", t)
    if not mq:
        return None
    quando = mq[1]
    texto = (t[:mq.start()] + " " + t[mq.end():])
    texto = re.sub(r"^.*?\b(me )?(lembra|lembre|avisa|avise|desperta|acorda)\w*\s*(me\s*)?", "", texto).strip()
    texto = re.sub(r"^(de |que |pra |para )", "", texto).strip() or ("Alarme" if alarme else "Lembrete")
    return "criar_lembrete", {"texto": texto, "quando": quando, "alarme": alarme}


@r(r"\b(alarme)\b.*\b(às|as|para|pras|pra)\s*(?P<q>[\w: ]+)")
def _(m, t): return "criar_lembrete", {"texto": "Alarme", "quando": m["q"], "alarme": True}


@r(r"\b(meus|quais|lista|ler|lê|le)\b.*\blembretes\b")
def _(m, t): return "listar_lembretes", {}


@r(r"^(anota|anote|salva uma nota|nota)\b\s*(que|aí|ai)?\s*(?P<x>.+)")
def _(m, t):
    x = m["x"].strip()
    if re.search(r"\b(compras?|comprar|tarefa|preciso|tenho que)\b", t):
        texto = re.sub(r"^(na lista de compras|na lista|uma tarefa|tarefa)?\s*(que\s*)?(eu\s*)?(preciso|tenho que)?\s*", "", x)
        return "adicionar_tarefa", {"texto": texto or x, "lista": "compras" if "compra" in t else "geral"}
    return "anotar", {"texto": x}


@r(r"\b(minhas|ler|lê|le|quais)\b.*\bnotas\b")
def _(m, t): return "ler_notas", {}


@r(r"\b(adiciona|coloca|cria|bota)\w*\b.*\btarefa\b\s*(de |para |pra )?(?P<x>.+)")
def _(m, t): return "adicionar_tarefa", {"texto": m["x"]}


@r(r"\b(minhas|quais|lista|ler|lê|le)\b.*\btarefas\b")
def _(m, t): return "listar_tarefas", {}


@r(r"\b(conclui|termina|marca como feita|já fiz|ja fiz)\w*\b\s*(a tarefa\s*)?(?P<x>.+)")
def _(m, t): return "concluir_tarefa", {"texto": m["x"]}


@r(r"\b(bebi|tomei)\b.*\b(água|agua|copo)")
def _(m, t):
    n = re.search(r"(\d+)", t)
    return "beber_agua", {"copos": int(n[1]) if n else (2 if "dois" in t else 1)}


@r(r"\bmodo (estudo|foco|concentração|pomodoro)\b|\bpomodoro\b")
def _(m, t):
    if re.search(r"\b(desliga|para|sai|encerra|termina)", t):
        return "parar_foco", {}
    n = re.search(r"(\d+)\s*min", t)
    return "modo_foco", {"minutos": int(n[1]) if n else 25}


@r(r"\b(vai chover|previsão|previsao|clima|tempo lá fora|temperatura|está frio|está calor|tá frio|tá calor)\b")
def _(m, t):
    c = re.search(r"\b(?:em|no|na)\s+([A-Za-zÀ-ú ]{3,}?)\s*(?:hoje|amanhã|amanha|\?|$)", t)
    return "previsao_tempo", {"cidade": c[1] if c and c[1] not in ("hoje", "amanhã") else "",
                              "dia": "amanha" if re.search(r"amanh", t) else "hoje"}


@r(r"\b(quanto (tá|está|ta|esta|custa)|cotação|cotacao|valor d[oa])\b.*\b(dólar|dolar|euro|libra|bitcoin|iene|peso|ethereum)\b")
def _(m, t):
    moeda = re.search(r"(dólar|dolar|euro|libra|bitcoin|iene|peso|ethereum)", t)[1]
    return "cotacao_moeda", {"moeda": moeda}


@r(r"^(quanto é|quanto e|calcula|quantos é)\s+(?P<x>.+)|^(?P<y>[\d.,]+\s*(%\s*de|mais|menos|vezes|x|\*|/|\+|-|dividido)\s*.+)")
def _(m, t):
    x = m["x"] or m["y"]
    return ("calcular", {"expressao": x}) if re.search(r"\d", x) else None


@r(r"\b(notícias|noticias|novidades do dia|manchetes)\b")
def _(m, t):
    a = re.search(r"\b(?:sobre|de)\s+(.+)$", t)
    assunto = a[1] if a and a[1] not in ("hoje", "do dia") else ""
    return "noticias", {"assunto": assunto}


@r(r"\b(que horas|que hora|horas são|hora é)\b")
def _(m, t): return "hora_atual", {}


@r(r"\b(que dia é|que dia e|data de hoje|qual a data|dia é hoje)\b")
def _(m, t): return "data_atual", {}


@r(r"\b(quantos dias|quanto tempo) (faltam?|falta) (para|pra|pro|até) (o |a )?(?P<x>.+)")
def _(m, t): return "dias_ate", {"alvo": m["x"].rstrip("?")}


@r(r"\b(gera|crie|cria|gere)\w*\b.*\bsenha\b")
def _(m, t):
    n = re.search(r"(\d+)", t)
    return "gerar_senha", {"tamanho": int(n[1]) if n else 16}


@r(r"\bcara ou coroa\b")
def _(m, t): return "cara_ou_coroa", {}


@r(r"\b(rola|joga)\w* (um )?dado\b")
def _(m, t): return "rolar_dado", {}


@r(r"\b(conta|fala|me conta)\w* (uma )?piada\b")
def _(m, t): return "contar_piada", {}


@r(r"\bcopia\w* (o |a |meu |minha )?(pix|chave pix)\b")
def _(m, t): return "copiar_pix", {}


@r(r"\b(como (está|ta|tá|esta) (o )?(meu )?(pc|computador)|status do pc|verifica\w* (o )?(pc|computador)|"
   r"(pc|computador) (tá|está|ta) (travado|lento|pesado))\b")
def _(m, t): return "status_pc", {}


@r(r"\b(limpa|otimiza|acelera)\w*\b.*\b(pc|computador|temporários|temporarios)\b")
def _(m, t): return "limpar_pc", {}


@r(r"\b(organiza|arruma)\w*\b.*\b(área de trabalho|area de trabalho|desktop)\b")
def _(m, t): return "organizar_area_de_trabalho", {}


@r(r"\bdesfaz\w*\b.*\b(organiza|organização|organizacao)")
def _(m, t): return "desfazer_organizacao", {}


@r(r"\b(procura|encontra|acha|busca)\w* (o |um |a )?(arquivo|documento|planilha|foto|pdf)\s*(chamado |de nome )?(?P<x>.+)")
def _(m, t): return "procurar_arquivo", {"nome": m["x"].strip()}


def _app(t: str) -> str:
    return "spotify" if re.search(r"spot", t) else ""


@r(r"\b(que|qual)\b.*\b(música|musica|som)\b.*\b(é essa|e essa|tocando|está tocando|ta tocando|tá tocando)\b")
def _(m, t): return "musica_atual", {}


@r(r"^(pausa|pausar|pause|para a música|para a musica|para o spotify)\b|\b(pausa|pause|para)\w* (a |o )?(música|musica|vídeo|video|spotify|som)\b")
def _(m, t): return "controle_midia", {"acao": "pausar", "app": _app(t)}


@r(r"\b(play|plei|pley|plêi|plena)\b.*\b(música|musica|spotify)\b")
def _(m, t): return "controle_midia", {"acao": "play", "app": _app(t)}


@r(r"\b(dá|da|dar|de|dê|aperta|aperte|solta|coloca|bota)\s+(o |um |no )?play\b|^play\b|\bplay (no|na|do) \w+|"
   r"^(continua|continuar|despausa|retoma|volta a tocar)\b|\b(continua|despausa|retoma)\w* (a |o )?(música|musica|spotify)\b")
def _(m, t): return "controle_midia", {"acao": "play", "app": _app(t)}


@r(r"\b(próxima|proxima|pula|passa)\w*\b\s*(música|musica|faixa)?(\s+no spotify)?$")
def _(m, t): return "controle_midia", {"acao": "proxima", "app": _app(t)}


@r(r"\b(música anterior|musica anterior|volta a música|volta a musica|volta uma música)\b")
def _(m, t): return "controle_midia", {"acao": "anterior", "app": _app(t)}


@r(r"\b(aumenta|sobe|abaixa|diminui|baixa)\w*\b.*\bvolume\b|\b(volume|som)\b.*\b(\d+)|\b(muta|mudo|silencia)\b")
def _(m, t):
    n = re.search(r"(\d+)", t)
    if n:
        return "volume", {"nivel": int(n[1])}
    if re.search(r"muta|mudo|silencia", t):
        return "volume", {"acao": "mudo"}
    return "volume", {"acao": "diminuir" if re.search(r"abaixa|diminui|baixa", t) else "aumentar"}


@r(r"^(toca|tocar|coloca|põe|poe|bota)\b\s*(uma |um |a |o )?(música|musica|som)?\s*(d[oae]s?\s+)?(?P<x>.*?)(\s+no (spotify|youtube))?$")
def _(m, t):
    x = re.sub(r"\s*\b(no|na|do) (spotify|youtube)$", "", m["x"].strip()).strip()
    if not x or x in ("música", "musica", "algo", "spotify", "o spotify", "som"):
        return "controle_midia", {"acao": "play", "app": _app(t)}
    onde = "spotify" if "spotify" in t else "youtube" if "youtube" in t else ""
    return "tocar_musica", {"busca": x, "onde": onde}


@r(r"^(abre|abrir|abra|inicia|executa)\b\s*(o |a |os |as )?(?P<x>.+)")
def _(m, t):
    x = m["x"].strip()
    if re.search(r"\b(claude|codex)\b.*\b(e|pra|para)\b\s+\w+", x):
        ferr = "codex" if "codex" in x else "claude"
        tarefa = re.sub(r"^.*?\b(claude|codex)( code)?\b\s*(e|pra|para)\s*", "", x)
        return "delegar_programador", {"tarefa": tarefa, "ferramenta": ferr}
    return "abrir", {"nome": x}


@r(r"^(fecha|fechar|feche|mata)\b\s*(o |a )?(?P<x>.+)")
def _(m, t): return "fechar_programa", {"nome": m["x"].strip()}


@r(r"^(pesquisa|pesquise|procura no google|busca no google)\b\s*(sobre |por )?(?P<x>.+?)(\s+no (youtube|google))?$")
def _(m, t): return "pesquisar_web", {"termo": m["x"], "onde": "youtube" if "youtube" in t else "google"}


@r(r"\b(o que você sabe|o que voce sabe|o que você lembra) (sobre|de) mim\b")
def _(m, t): return "o_que_voce_sabe", {}


def interpretar(texto: str) -> tuple[str, dict] | None:
    t = texto.lower().strip().rstrip(".!?")
    for padrao, fn in REGRAS:
        m = padrao.search(t)
        if m:
            res = fn(m, t)
            if res:
                return res
    return None


# pedidos encadeados: "toca spotify e dá uma verificada no PC"
VERBOS = (r"toca|abre|abra|fecha|verifica|dá|da|me|cria|marca|anota|lembra|liga|desliga|pausa|aumenta|abaixa|"
          r"diminui|organiza|procura|pesquisa|copia|gera|conta|faz|inicia|coloca|limpa|bloqueia")


def dividir_pedidos(texto: str) -> list[str]:
    partes = re.split(rf"\s*(?:,\s*)?\b(?:e depois|depois|e também|e tambem|e então|e)\s+(?=(?:{VERBOS})\b)", texto, flags=re.I)
    return [p.strip() for p in partes if p and p.strip()]
