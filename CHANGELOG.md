# Histórico de versões

## 2.1.0 — Assistente no celular

- O celular **responde falando** quando você fala com ele.
- Novo: **ouvir "Sexta-Feira" sempre** no celular, mesmo com a tela apagada (voz offline, no aparelho).
- Novo: **ligar o PC à distância** (Wake-on-LAN): um celular que fica em casa recebe o pedido do outro pelo Tailscale.
- Novo: tela **"O PC não respondeu"** no app, com o botão **Ligar o PC**; abre a Sexta-Feira sozinha quando o PC volta.
- O PC informa o MAC da placa de rede ao conectar; rotas novas para o app do celular (token do aparelho).
- Guia: `dispositivos/DOCUMENTATION/LIGAR_O_PC.md`.

## 2.0.1 — Correções de comandos

- «Abra o explorador de arquivos» agora funciona (também aceita «arquivos», «gerenciador de arquivos», «explorer»).
- Novo: «feche o bloco de notas», «feche o Brave»… fecha as janelas daquele programa no PC.
- Novo: «feche todas as janelas/páginas do computador» (pede confirmação no PC; programas com algo não salvo perguntam antes).
- Pedido para um aparelho que não faz aquilo explica que dá para tocar em «Automático».
- Botão «Remover» em aparelhos offline (dois toques) para apagar pareamentos antigos.

## 2.0.0 — 30/11/2026 · Sexta-Feira em todos os seus aparelhos

**Novidades**
- **App Android** (POCO, Galaxy e qualquer Android 8+): baixe o APK, leia o QR Code do PC e pronto.
  Fale com a Sexta-Feira pelo celular (microfone do Android), veja seus aparelhos e o histórico ao vivo,
  e receba avisos e falas mandados pelo PC.
- **Conexão por QR Code**, de casa ou de fora de casa, pela rede privada do **Tailscale** (grátis).
  O PC não fica exposto na internet.
- **Interface nova** com animações fluidas (acompanha monitores de 90/120/144 Hz) e o núcleo animado.
- **Ilha dinâmica** no topo da tela: o que você está falando, o resultado de cada pedido,
  aparelhos conectando e pedidos de confirmação com botões ali mesmo.
- **Comandos assinados**: cada pedido enviado a um aparelho é conferido (HMAC) antes de executar.
  Ações sensíveis, como desligar o PC, sempre pedem o seu clique.
- **Palavra de ativação "Sexta-Feira"** com reconhecimento de voz offline no PC.
- Instalação em um clique: `instalar-dispositivos.bat`.

**Onde está**: `dispositivos/` (programa do PC) e `android/` (app). Guia completo em
[`dispositivos/DOCUMENTATION/SEXTA_FEIRA.md`](dispositivos/DOCUMENTATION/SEXTA_FEIRA.md).

## 1.x

Assistente de voz para o PC: música, lembretes, timers, alarmes, clima, cotações, notícias, tarefas,
organização de arquivos, verificação e limpeza do PC, personalidades, vozes e IA local (Ollama).
Continua igual na 2.0 (`instalar.bat` / `iniciar.bat`).
