# Sexta-Feira — etapa 1

Interface nova e fluida, ilha dinâmica no topo da tela, voz no PC e o celular conectado por QR Code
(também de fora de casa). As próximas etapas trazem as outras funções dos vídeos de referência
(Meu PC/otimizador, memória, música, clima, rotinas, escolha da IA).

## Instalar (Windows 10)

1. Recomendado: **Python 3.13** (python.org, marque "Add python.exe to PATH"). O 3.15 é novo demais:
   a janela nova e a voz podem não ter pacotes prontos para ele.
2. Dois cliques em `install.bat`. Ele usa o Python 3.13/3.12 se existir e baixa a interface (~250 MB).
3. Dois cliques em `criar_atalho.bat` e abra a **Sexta-Feira** pelo atalho da Área de Trabalho.
   Na primeira vez, o PC se pareia sozinho.
4. Voz no PC: `instalar_voz.bat` (baixa o modelo de voz em português, ~30 MB).

Fechar a janela principal encerra tudo (núcleo, agente, voz e a ilha).

## Usar

- Escreva na barra de baixo ou clique no microfone e diga: **"Sexta-Feira, abra o bloco de notas no computador"**.
  Dizer só "Sexta-Feira" deixa ela ouvindo o próximo trecho por 8 segundos. "Cancela" desiste.
- A **ilha dinâmica** (pílula no alto da tela) mostra: o que você está falando, o resultado de cada pedido,
  aparelhos que conectam/caem e pedidos de confirmação (com os botões ali mesmo). Passe o mouse para ver
  relógio, data e aparelhos.
- Ações sensíveis (desligar o PC) **só acontecem depois do seu clique** em Confirmar — nunca por voz, nunca pelo celular.
- **Parar tudo** (barra lateral) bloqueia o envio de comandos para todos os aparelhos.
- Ajustes → "Desempenho da animação" mostra os quadros por segundo reais no seu monitor.

## Celular (POCO F7 e S20 FE)

**Jeito mais fácil: o app Android.** Baixe o APK em
[Releases](https://github.com/EPLS21/sexta-feira/releases/latest/download/sexta-feira.apk), instale
(o Android pede para permitir "instalar apps desta fonte"), abra e toque em **Ler QR Code do PC**.
No app, o microfone, a fala e as notificações usam o próprio Android. Os passos abaixo valem também
para quem preferir usar pelo navegador.


O "app" do celular é instalado direto do PC, sem loja: é a mesma interface, aberta pelo link do QR Code.

1. Instale o **Tailscale** no PC e nos dois celulares (tailscale.com/download, Play Store) e entre **com a mesma conta**.
2. No painel do Tailscale (login.tailscale.com → DNS): deixe **MagicDNS** ligado e ative **HTTPS Certificates**.
3. Na Sexta-Feira do PC: **Celular → Ativar acesso remoto**. Ela confere se o endereço respondeu.
   (Se o Tailscale pedir para ativar o HTTPS, a mensagem traz o link: abra, ative e clique de novo.)
4. **Gerar código** e aponte a câmera do celular para o QR. Toque em **Conectar** e permita notificações.
5. No Chrome do celular: menu ⋮ → **Instalar app** (ou "Adicionar à tela inicial"). Pronto: ícone da Sexta-Feira.

Com o app aberto, o celular: vê os aparelhos e o histórico ao vivo, manda pedidos por texto ou pelo
microfone (reconhecimento do próprio Chrome), e **executa** "fale …" e "avise …" vindos do PC
(confere a assinatura de cada comando antes). Funciona em casa e fora de casa, pelo Tailscale.

Segurança: o núcleo continua ouvindo só no próprio PC (127.0.0.1); o Tailscale publica o endereço HTTPS
**apenas para os aparelhos da sua conta**. Cada celular tem um token próprio; para cortar o acesso de um
aparelho, remova-o no PC.

## O que foi testado (252 testes automáticos, em Linux)

- Núcleo, pareamento, fila, confirmação, emergência, assinatura dos comandos (como antes).
- **QR Code**: gerador próprio conferido com o leitor do OpenCV em todos os tamanhos (1 a 213 caracteres),
  inclusive lendo o QR **da tela renderizada**.
- **Interface** num Chromium real: telas do PC e do celular, sem erros; celular cabe em 412 px sem rolagem lateral;
  pareamento pelo link do QR; o celular aceita comando assinado pelo PC e **recusa** comando adulterado (WebCrypto).
- **Desempenho**: sem limite de quadros, o núcleo animado rodou a ~740 quadros/s gastando ~0,35 ms por quadro
  (um quadro de 144 Hz tem 6,9 ms). Isso num Chromium **sem placa de vídeo**.
- **Ilha**: todos os estados e o tamanho de janela pedido em cada um.
- **Voz do PC** de ponta a ponta com um núcleo real e um microfone simulado; palavra "Sexta-Feira" nas grafias
  "sexta feira", "sexta-feira", "sextafeira"; "sexta" sozinha não ativa.
- **Tailscale**: todos os caminhos (não instalado, deslogado, sem MagicDNS, ativo, HTTPS pendente, endereço que não responde)
  com respostas simuladas.

## Limitações conhecidas

- **A janela Qt nunca foi aberta** — o ambiente de desenvolvimento não tem PySide6. A interface dentro dela foi testada
  no Chromium (o mesmo motor do QtWebEngine), mas a janela, a **ilha transparente sempre no topo** e o ícone precisam
  ser conferidos no seu PC. Se a ilha aparecer com fundo preto em vez de transparente, me avise.
- 90+ fps dependem do monitor ser de 90/120/144 Hz e da placa de vídeo; num monitor de 60 Hz a animação fica em 60.
- O Tailscale real, o WebSocket real pelo HTTPS e o app instalado no POCO/S20 **não foram testados de verdade**.
- No celular, os comandos só executam com o app **aberto** (o navegador não roda em segundo plano); o reconhecimento
  de voz do Chrome usa a internet do Google.
- Sem Tailscale (só Wi-Fi de casa, `http://`), o celular não consegue conferir assinaturas nem instalar o app:
  ele recusa executar comandos, por segurança.
- A voz do PC precisa do Python 3.13/3.12 se os pacotes de voz não existirem para o seu Python.
