# Avell Fan no STORM 570 TI

Esta variante atende ao **Avell 570 TI, placa STORM 570 TI, SKU NB004703, EC 1.14**. A referência de hardware usa Ubuntu 26.04.1 amd64, kernel 7.0.0-48-generic e Secure Boot ativo com a chave local do DKMS cadastrada. Outros kernels e revisões ainda precisam de validação.

O aplicativo identifica o modelo pelo DMI. No STORM, usa a telemetria de `avell570` e os perfis de `avell-storm570` publicados pelo [módulo WMI](../storm570/driver/storm570_wmi.c). As ventoinhas ficam sob controle do firmware no uso diário. Para o C62 LIV, continuam disponíveis o serviço, o editor de curvas e o driver originais do [Avell Fan](../README.md).

A [validação da V47](#resultados-da-v47) usou a interface do clone e o módulo recarregado na sessão. Em 19/12, uma segunda série confirmou a V47 carregada no boot com a fonte conectada. Os [resultados da V49](#resultados-da-v49) cobrem a instalação e o ciclo de energia na tomada após a recarga.

## Começar sem alterar o notebook

Com o módulo V46, V47, V48 ou V49 já carregado e os perfis nativos habilitados, rode na raiz do clone, sem sudo.

```bash
./avell-fan status
./avell-fan curva estado
./avell-fan-gui
```

No STORM, `./testar.sh` sem argumentos faz a mesma leitura de `status`. Se o driver estiver ausente, instale a variante correta antes de prosseguir. O painel mostra temperaturas de CPU e GPU, PWM solicitado em porcentagem e o histórico dos últimos cinco minutos. A conversão dos contadores para RPM ainda não foi calibrada.

## Pacotes para Ubuntu amd64

O conjunto atual reúne a interface `1.1+storm5` com Monitor, Ventoinhas e Iluminação, o Avell Luz `0.2.0-1+storm3` e o DKMS `49-1+storm1`. O Avell Luz recebeu a mesma revisão da CLI compartilhada, sem mudanças no protocolo de iluminação. O APT também resolve a dependência de `python3-gi-cairo` para o gráfico.

**A V49 é experimental.** No NB004703, a V49 completou o ciclo na tomada em `08/80`. O ciclo pelo aplicativo em `08/00` e a entrada automática em Custom foram avaliados apenas em simulação. O firmware continua responsável pela ventilação nos perfis nativos.

**Use apenas a variante STORM neste modelo.** O instalador e o pacote genéricos usam outro controlador WMI. O pacote de interface STORM declara conflito com `avell-fan`. Se já houver uma instalação manual em `/usr/local` ou um serviço legado em execução, confira a migração antes de remover pacotes. Quem já tem o driver e o Avell Luz pode testar a interface diretamente pelo clone.

Com Git, Make, dpkg-dev e os cabeçalhos correspondentes ao kernel, gere os três pacotes sem sudo. O módulo precisa da API de `platform_profile` do kernel de referência.

```bash
./packaging/build-storm570.sh
cd dist/storm570
sha256sum -c SHA256SUMS
apt-get -s install ./avell-storm570-dkms_49-1+storm1_amd64.deb ./avell-luz_0.2.0-1+storm3_amd64.deb ./avell-fan-storm570_1.1+storm5_amd64.deb
```

Para instalar o conjunto, confira a simulação e execute na mesma pasta. A remoção do pacote genérico também remove seu DKMS `avell-fan-drivers`. Para manter a instalação genérica enquanto avalia o driver, use o [teste isolado](#testar-só-o-dkms-v49-com-a-interface-do-clone).

```bash
sudo apt install ./avell-storm570-dkms_49-1+storm1_amd64.deb ./avell-luz_0.2.0-1+storm3_amd64.deb ./avell-fan-storm570_1.1+storm5_amd64.deb
```

Revise a transação do APT. Em uma instalação com o pacote genérico anterior, o APT propõe removê-lo e substituir sua interface pela variante STORM. O pacote `python3-gi-cairo` é necessário para desenhar o gráfico. O DKMS compila o módulo para a máquina de destino. Com Secure Boot, confirme a assinatura e o cadastro da chave antes de depender da carga no próximo boot. A instalação não substitui o módulo já carregado. Após a recarga ou o próximo boot, confira o vínculo antes de testar os controles.

```bash
dkms status -m avell-storm570
modinfo -F signer storm570_wmi
cat /sys/module/storm570_wmi/version
cat /sys/module/storm570_wmi/parameters/perfis_nativos
powerprofilesctl list
avell-fan status
```

Para a compilação atual, o esperado é versão 49, parâmetro `Y` e driver de plataforma `platform_profile`. O pacote da interface não instala o serviço de controle legado, módulos TUXEDO ou regras de sessão. Para remover só a interface, use `sudo apt remove avell-fan-storm570`. Os pacotes `avell-luz` e `avell-storm570-dkms` podem ser removidos separadamente. A remoção do DKMS só se reflete no módulo em memória após descarregamento ou novo boot.

### Testar só o DKMS V49 com a interface do clone

Na raiz do clone, com o Avell Luz já instalado, gere e instale apenas o módulo.

```bash
(cd storm570 && sh empacotamento/gerar-dkms.sh)
(cd storm570/artefatos/pacotes && sha256sum -c avell-storm570-dkms_49-1+storm1_amd64.deb.sha256)
sudo apt install ./storm570/artefatos/pacotes/avell-storm570-dkms_49-1+storm1_amd64.deb
dkms status -m avell-storm570
modinfo -F version storm570_wmi
modinfo -F signer storm570_wmi
cat /sys/module/storm570_wmi/version
```

O `modinfo` consulta a versão no disco. O sysfs mostra a versão em execução, que pode continuar em uma versão anterior até a recarga ou o próximo boot. Aguarde o fim de qualquer ensaio de ventoinhas antes de recarregar. Abra a interface atualizada do clone para reconhecer a V49. Os scripts de recarga das versões anteriores são específicos de cada transição.

## Botão físico e painel Energia

| Comando | Ubuntu | Firmware | LED |
| --- | --- | --- | --- |
| `avell-fan perfil economia` | Economia de energia | Office | Verde |
| `avell-fan perfil equilibrado` | Balanceado | Game | Azul |
| `avell-fan perfil desempenho` | Desempenho | Turbo | Roxo |

O botão de velocímetro e o painel usam o mesmo perfil de plataforma. `avell-fan proximo` percorre os modos disponíveis. O aplicativo usa `powerprofilesctl` e confere a resposta na plataforma. Turbo exige a fonte AC0. Em `custom`, com o controlador ocupado ou com seletores desconhecidos, o driver pode recusar a troca. Verifique a leitura após usar o botão físico. O controle de carga da bateria, o Fn Lock e os comandos manuais do C62 ficam indisponíveis nesta variante.

Durante uma solicitação de troca pelo Avell Fan, os seletores ficam temporariamente desativados. Se o Ubuntu indicar que a escrita em `platform_profile` encontrou o controlador ocupado, o aplicativo verifica o estado após 250 ms. Se o perfil de origem e a alimentação continuarem iguais, ele repete o pedido uma única vez. Se o perfil solicitado já estiver ativo, o aplicativo consulta o Ubuntu para confirmar a mudança. Uma troca bem-sucedida limpa o aviso de erro da troca anterior.

### Leituras do monitor

A V47 serializa as consultas do botão, do painel, de `fan_profile_state` e de `hwmon` com as trocas de perfil. Os ensaios longos de ventoinhas mantêm a exclusão das trocas. Durante uma sessão temporizada, o monitor ainda pode usar a última amostra da sessão. A V47 não altera as curvas nem grava novos valores nos seletores.

O monitor consulta o módulo em segundo plano. Se o controlador estiver ocupado (`EAGAIN` ou `EBUSY`), o aplicativo repete apenas a leitura afetada, até quatro vezes. Se a coleta ainda falhar por ocupação, a janela mantém os valores anteriores enquanto a última amostra tiver menos de 2,5 segundos. O gráfico recebe apenas amostras completas.

Se a ocupação persistir ou ocorrer outro erro de leitura, o painel exibe **WMI indisponível** e desativa os seletores até obter uma amostra válida. Para conferir o estado pelo terminal, use `./avell-fan status` no clone e compare o perfil com `powerprofilesctl get`.

## Teclado, barra e iluminação de partida

A aba **Iluminação** do [Avell Fan](../storm570/iluminacao.py) controla o teclado e a barra na própria janela GTK 3. Ela usa a CLI instalada do Avell Luz e a política polkit existente. O [aplicativo GTK 4 independente](../storm570/linux/avell-luz-gui.py) continua disponível. Ao abrir a aba ou clicar em **Atualizar**, a interface consulta a última configuração aplicada pelo Avell Luz nesta sessão, sem enviar cores. Se ainda não houver configuração salva, a interface identifica os valores sugeridos.

- **Teclado virtual · ABNT2** permite selecionar várias das 102 teclas. Clique nas teclas, depois em uma cor ou em **Outra cor**. A faixa inferior indica a cor configurada. O contorno laranja indica a seleção. Após pintar, a seleção é desfeita para formar outro grupo. **Limpar seleção** desmarca as teclas. **Apagar selecionadas** atribui preto apenas a elas.
- **Teclado inteiro** e **WASD e setas** substituem a composição do teclado ao escolher uma cor. No segundo modo, as demais teclas ficam apagadas. O brilho é global para o teclado.
- **Barra de luz** tem cor, brilho, efeito e velocidade próprios. A velocidade fica indisponível para Single. Alterar só o teclado preserva a animação da barra. Cada interruptor apaga ou restaura o respectivo dispositivo.
- Em **Perfis de iluminação**, escolha teclado, barra ou ambos antes de abrir ou salvar um JSON. Abrir um perfil aplica a configuração selecionada. Para editar uma composição feita em outro aplicativo, use **Atualizar** antes de começar.
- **Ao ligar…** grava separadamente o padrão permanente de um dispositivo. Requer seleção explícita, confirmação e autorização administrativa. Os ajustes da sessão não alteram esse padrão.

Para testar pelo clone, use `./avell-fan-gui` sem sudo. Salve um perfil antes de testar. Na aba virtual, marque Esc, Ç e 5 do bloco numérico e escolha verde. Verifique se as outras teclas mantêm as cores e se a animação da barra continua. Para reverter, abra o perfil salvo com o destino **Teclado**.

Os comandos de iluminação também continuam disponíveis no terminal.

```bash
avell-fan luz rgb 000000 15 --listar-teclas
avell-fan luz perfil-luz aplicar /usr/share/avell-luz/perfis/wasd-vermelho-raindrop.json --simular
avell-fan luz barra breathing --cor 00ff00 --brilho 75 --velocidade 3
avell-fan luz barra raindrop
avell-fan luz teclado apagar
avell-fan luz teclado restaurar
```

Remova `--simular` para aplicar o exemplo de WASD e setas em vermelho com Raindrop azul. Para salvar as duas composições, aplique ambas na sessão atual e use `avell-fan luz perfil-luz salvar "$HOME/luz.json"`. Para restaurar uma parte, use `avell-fan luz perfil-luz aplicar "$HOME/luz.json" --dispositivo barra` ou escolha `teclado`.

As prévias abaixo não gravam a partida. Acrescente `--aplicar` somente para salvar o padrão Welcome por USB. A seleção persiste após desligar, inclusive após remover o pacote.

```bash
avell-fan luz welcome salvar-usb teclado gaming --cor ff0000
avell-fan luz welcome salvar-usb barra raindrop
```

## Ventoinhas e curvas temporárias

Em **Ventoinhas**, o seletor de energia é o mesmo do **Monitor**. Ao trocar o perfil, o firmware ajusta a ventilação. Os cartões mostram temperatura e PWM solicitado. O gráfico abaixo dos cartões mostra uma proposta de curva. Abrir a aba, editar, salvar ou simular mantém a política atual do firmware.

1. Selecione **CPU** ou **GPU**. Arraste um ponto verticalmente ou escolha o nível e digite a porcentagem. A linha tracejada indica o mínimo permitido. Cada nível respeita também os dois vizinhos.
2. Para testar a edição no modelo inicial, ajuste T1 da CPU de 30% para 33% e T1 da GPU de 35% para 32%. Clique em **Simular**. A CLI valida as duas tabelas sem enviar comandos ao controlador. A simulação não prevê temperaturas ou RPM.
3. **Salvar curva…** cria um JSON com os dois canais, sem substituir arquivos existentes. **Abrir…** lê uma tabela M4T1. **Restaurar padrão** atua no canal selecionado e **Desfazer** recupera os dois canais da última abertura ou gravação.

Para elevar vários pontos de uma vez, escolha **Mínimo do canal** e clique em **Elevar mínimo**. Só os pontos abaixo desse valor no canal selecionado sobem. É uma edição pontual da curva. Para reduzir valores depois, edite os pontos, desfaça ou restaure o padrão.

O cartão de cada canal mostra o PWM solicitado pelo controlador e a **Prévia** da curva editada. A faixa destacada acompanha o nível estimado pela temperatura. A prévia começa pelos limiares de subida e usa os de descida para simular a histerese nas amostras seguintes. Sem temperatura válida, a estimativa é descartada. O nível real do firmware pode diferir.

O [modelo M4T1](../storm570/perfis-linux/M4T1-GPU30-T1-35.json) contém 16 níveis por canal. O gráfico mostra T0 a T10 com os limiares de subida. T0 cobre a faixa inicial. T10 solicita 100% a 85 °C na CPU e 81 °C na GPU. Os níveis reservados T11 a T15 permanecem em 100%. O editor preserva os limiares de subida e descida da tabela do EC 1.14.

Para simular o mesmo ajuste pelo terminal no clone, execute

```bash
./avell-fan curva aplicar storm570/perfis-linux/M4T1-GPU30-T1-35.json --ponto-cpu T1=33 --ponto-gpu T1=32 --minutos 1 --simular
```

### Diagnóstico sem escrita

**Verificar seletores** executa o equivalente a `./avell-fan curva diagnostico --seletores`. A consulta compara os cinco registradores com a base M4T1 sem ler a tabela. Mesmo se os seletores coincidirem, a aplicação temporária exige a verificação completa.

`./avell-fan curva diagnostico` lê os cinco seletores antes e depois do banco de 96 bytes. Descarta a amostra se os seletores ou a sessão mudarem entre leituras. Uma base compatível ainda está sujeita às proteções do módulo. Durante essa consulta, a leitura do banco pode ocupar o controlador por alguns segundos.

Para observar trocas no painel, use `./avell-fan curva diagnostico --observar 300`. O observador consulta apenas os seletores e a sessão, espera dois segundos entre consultas e imprime mudanças com horário. Ele termina após o intervalo escolhido (máximo de 900 segundos) ou se a sessão sair de repouso. Deixe cada perfil estabilizar por dez segundos. A amostragem permite comparar estados estáveis, mas não determina a ordem das escritas do firmware.

#### Sonda de entrada em Custom

No clone, com a V47, V48 ou V49 carregada, execute uma consulta pontual sem sudo.

```bash
./avell-fan curva sonda-custom
```

A [sonda](../storm570/linux/stormctl.py) lê a tabela uma vez e compara os seletores com os estados Office e Custom das [quatro bases simuladas](#transação-de-custom-em-memória). No GX, só os seletores têm referência conhecida. Os estados Custom da bancada, da V47 e da V48 são projeções do ensaio. A sonda também distingue a base do experimento antigo de alteração de flag (`00/60/00/04/80`) das condições de curva M4T1. Ela não aciona `fan_custom_probe`, não pede troca de perfil e não habilita a aplicação.

A consulta exige repouso e descarta a amostra se detectar mudança de sessão, alimentação, identificação, registro de falha ou seletores entre as leituras. Confere as temperaturas antes e depois da tabela. Uma leitura pontual não detecta necessariamente mudanças transitórias entre amostras. O código de saída zero indica que a consulta foi concluída, sem autorizar escritas.

Em 19 de dezembro de 2026, duas coletas na tomada em Desempenho confirmaram a V47 em `idle`, tentativa zero, `0740/078e=1a/fc` e 96 bytes zerados. A CPU ficou entre 53 e 54 °C e a GPU entre 42 e 43 °C.

| Amostra | 0751 | 07c5 | 07c6 | 0741 | 0727 |
| --- | --- | --- | --- | --- | --- |
| V47 em Desempenho | `30` | `08` | `00` | `80` | `80` |
| V40 em Desempenho, registro anterior | `30` | `20` | `00` | `04` | `80` |
| V47 com apenas o par de modo projetado em memória | `00` | `08` | `00` | `80` | `c0` |
| Base de curvas M4T1 | `00` | `20` | `00` | `00` ou `04` | `c0` |

Mesmo com o par projetado, `07c5` e `0741` impedem a compatibilidade com a bancada. A comparação com a V40 mostra que o mesmo perfil de energia admite estados diferentes. A causa da diferença e a ordem de escrita do GX permanecem em investigação.

### Aplicação supervisionada em bancada

**Aplicar curva** fica desabilitado nos perfis nativos. O port validou sessões temporárias com a base personalizada de bancada. A interface não força a transição para essa base. A indicação `custom` sozinha é insuficiente. A CLI confere fase `idle`, `0751/07c5/07c6=00/20/00`, `0741=00` ou `04`, `0727=c0` e os 96 bytes zerados antes de solicitar autorização.

A interface exige fonte conectada, leituras válidas de CPU e GPU abaixo de 75 °C e confirmação explícita. Mantenha o notebook em repouso e não suspenda durante o ensaio. A escrita usa `pkexec` na interface e `sudo` no terminal. O módulo controla o prazo de 1 a 5 minutos e inicia a restauração. A CLI confere o retorno ao firmware. Durante o ensaio, o painel mostra a última amostra da sessão. **Voltar ao automático** solicita a parada da tentativa identificada a partir da primeira medição ativa.

Consulte `./avell-fan curva estado` e use `./avell-fan curva automatico` para solicitar o retorno antecipado pelo terminal. Se a base for recusada ou houver recuperação pendente, interrompa o ensaio. A interface e o pacote registram ensaios em `$XDG_STATE_HOME/avell-fan/curvas` (por padrão `~/.local/state/avell-fan/curvas`). A CLI do clone usa `storm570/logs/linux/novos/`, fora do Git.

## Fluidez da sessão Ubuntu (opcional)

O [guia de fluidez](../storm570/perfis-fluidez/README.md) traz os perfis de referência, as medições com 4 e 8 workers e a reversão. A partir do clone, `./avell-fan fluidez estado` apenas consulta a sessão. O comando `./avell-fan fluidez comparar 06-oomd 07-cargas` compara os arquivos de referência. O perfil 07 mantém a NVIDIA ativa, configura alertas de pressão e limita as cargas reconhecidas a uma cota de 4 CPUs, 8 GiB antes da desaceleração, teto de 12 GiB e até 4 GiB de swap. O consumo de bateria pode aumentar.

Os pacotes não ativam essas políticas. Confira UID, GPU e caminhos antes de optar por elas. Em instalações anteriores continue usando o clone que iniciou o monitor para alterar ou reverter o perfil. Os dois clones compartilham os nomes das unidades e usam caminhos diferentes.

## Verificação para colaboradores

```bash
make -C storm570 verificar
xvfb-run -a python3 tests/gui_storm570.py
make -C storm570/driver
```

Os testes offline cobrem o EC simulado, restrições de energia, leitura de sensores e transporte HID simulado. O teste GTK exercita os dois modelos com dados simulados, incluindo o mapa ABNT2, perfis parciais e a recuperação após falhas no STORM. A compilação usa os cabeçalhos do kernel local e não carrega o módulo.

## Resultados da V47

Testes de 18 de dezembro de 2026 no NB004703 com EC 1.14, Ubuntu 26.04.1 amd64 e kernel `7.0.0-48-generic`. O DKMS instalou e assinou o módulo do pacote `47-1+storm1`. A troca da V46 para a V47 foi feita por recarga, com `perfis_nativos=Y`. A interface rodou diretamente do clone com o Avell Luz já instalado.

### Monitor e perfis de energia

| Ensaio | Resultado observado |
| --- | --- |
| Monitor aberto por dois minutos | 121 de 121 amostras válidas, com 605 leituras de temperatura, PWM e perfil. Nenhum aviso de WMI indisponível. |
| Consultas durante o monitoramento | 50 de 50 pares de leituras de `fan_profile_state` e `platform_profile` concordaram em Desempenho. |
| Na tomada | Seis trocas pela interface e seis pelo botão. Nos dois casos, Balanceado → Economia → Desempenho se repetiu duas vezes. |
| Na bateria | Quatro trocas pelo botão e três pela interface entre Balanceado e Economia. Desempenho ficou desabilitado no Avell Fan. |
| Troca de alimentação com o sistema ativo | Ao conectar a fonte, o perfil passou para Desempenho. Ao desconectar, voltou ao último perfil usado na bateria, Economia ou Balanceado conforme o ensaio. |

O LED, o Avell Fan e o painel do Ubuntu acompanharam as trocas. Após o uso do botão, o Ubuntu levou alguns segundos para refletir o modo do firmware em algumas amostras. A recuperação de escritas recusadas por ocupação foi exercitada em simulação. O teste de quatro threads e 4.000 acessos também usa travas simuladas em espaço de usuário.

A V47 reconhece a combinação `08/00/80/80` dos registradores `07c5/07c6/0741/0727`. Ela foi observada na V46 após retomar de `s2idle` na tomada, durante um ciclo completo do botão em que apenas `0751` mudou (`30 → 20 → a0 → 30`). A combinação `00/00/00/80`, vista anteriormente, continua bloqueada para escrita. A origem do estado inicial `custom` com LED azul na V46 permanece em investigação.

### Inicialização e seletores da V47

Com a fonte conectada em 19/12/2026, as 108 amostras do boot mostraram `0751/07c5/07c6/0741/0727=30/00/00/00/80`. A primeira terminou antes da ativação de nvidia-powerd, UPower e power-profiles-daemon. Os horários de ativação foram confirmados separadamente pelo systemd. O Ubuntu indicou Desempenho.

O par `07c5/0741` passou de `00/00` para `08/00` na janela da primeira suspensão na tomada. A nova base persistiu em ciclos do botão, troca da fonte e outras suspensões. Em 36 amostras na bateria, Balanceado → Economia → Balanceado mudou apenas `0751`. A V47 também registrou `08/80` em outro boot. A causa da subida de `0741[7]` permanece desconhecida.

A V48 conserva as restrições de escrita da V47. Nos estados `00/00` e `08/00`, o botão pode mudar o modo pelo firmware mesmo quando o driver recusa um pedido do painel. Os testes do EC simulado cobrem a recusa da curva antes de escrever para `00/00`, `08/00`, `08/80` e `40/00` nos modos nativos.

### Suspensão e retomada

Cada cenário abaixo teve um ciclo de `s2idle` concluído pelo kernel. As leituras de perfil aos 4 e 15 segundos após a retomada coincidiram com o Ubuntu e com a indicação visual do LED.

| Alimentação ao suspender → ao retomar | Perfil antes → depois | LED após retomar | Despertar ao mudar a fonte |
| --- | --- | --- | --- |
| Bateria → bateria | Balanceado → Balanceado | Azul | Sem troca de fonte |
| Tomada → tomada | Desempenho → Desempenho | Roxo | Sem troca de fonte |
| Tomada → bateria | Desempenho → Balanceado | Azul | Automático ao desconectar |
| Bateria → tomada | Balanceado → Desempenho | Roxo | Automático ao conectar |

Nos quatro ciclos, os contadores de falhas de suspensão e de congelamento de processos permaneceram inalterados. O Avell Fan manteve o mesmo processo e voltou a mostrar temperaturas e PWM. Os serviços de retomada reaplicaram a iluminação com sucesso. A conferência visual confirmou WASD e setas em vermelho e a barra com Raindrop azul.

**Atenção ao transportar o notebook.** Nos dois testes com mudança de alimentação e tampa aberta, o notebook despertou sozinho. A coleta registrou a mudança de `AC0` e a IRQ 9 do ACPI. O contador de despertares atribuído a `AC0` permaneceu zerado, por isso a origem exata do despertar continua em aberto. A V47 não modifica a política de despertar. O comportamento com a tampa fechada ainda não foi verificado.

Para repetir o teste, registre o perfil, o LED e os contadores abaixo, suspenda pelo menu do Ubuntu e aguarde 30 segundos. Nos cenários de troca, conecte ou desconecte a fonte com a tampa aberta e observe se há despertar espontâneo antes de usar o botão. Repita as leituras após a retomada e confira no diário se os dois serviços de iluminação executaram nesse ciclo.

```bash
./avell-fan status
powerprofilesctl get
grep . /sys/power/suspend_stats/{success,fail,failed_freeze}
journalctl -b -u storm570-retomar@teclado.service -u storm570-retomar@barra.service --since "5 minutes ago"
```

### Iluminação integrada e retomada do perfil multicolorido

Em 18 e 19 de dezembro de 2026, a aba **Iluminação** foi testada diretamente no clone com a V47 e o Avell Luz já instalado. As alterações de sessão funcionaram sem solicitar senha. O teste GTK simulou a confirmação e o cancelamento das quatro opções de **Ao ligar…**, sem gravar no controlador.

O perfil de referência usou brilho 50/50, fundo apagado e 17 teclas acesas. WASD e as quatro setas ficaram em vermelho, Esc, Ç e 5 numérico em verde, F1 a F3 em ciano e J, K e L em laranja. A barra usou Raindrop verde (`#00FF00`), brilho 75% e velocidade 3/4.

| Ensaio na interface | Resultado observado |
| --- | --- |
| Teclado virtual ABNT2 | **Limpar seleção** desmarcou as teclas. **Apagar selecionadas** apagou J, K, L e Ç. **Outra cor** aplicou dourado (`#FFD700`) ao Espaço e aos dois Enter. A restauração recuperou as 17 teclas. |
| Modos rápidos | O teclado inteiro ficou azul. Em seguida, apenas WASD e as setas ficaram em vermelho. A animação da barra continuou. |
| Barra | Single, Breathing, Impact e Raindrop funcionaram em verde. A troca de abas e **Atualizar** preservaram o Impact. O ajuste de brilho e velocidade do Breathing foi conferido visualmente. |
| Perfis JSON | A aplicação seletiva preservou o outro dispositivo. Após desligar os dois interruptores, aplicar o perfil completo religou ambos e recuperou a composição original. |

Dois ciclos adicionais de `s2idle` validaram esse perfil. Na tomada, o notebook retomou em Desempenho com LED roxo. Na bateria, retomou em Balanceado com LED azul e a opção Desempenho desabilitada. O firmware e o Ubuntu indicaram o mesmo perfil nas duas leituras após cada retomada. O Avell Fan manteve o mesmo processo, os dois serviços de iluminação concluíram com sucesso e os contadores de falhas permaneceram inalterados.

Em ambos os ciclos, o JSON exportado após a retomada foi idêntico ao perfil salvo. A exportação consulta o estado da sessão. A conferência visual confirmou as cores no teclado e a animação na barra. Esses ciclos usaram os serviços de retomada já instalados no notebook.

Após a retomada na bateria, a fonte foi reconectada com a sessão ativa. O firmware passou de Balanceado (`0751=20`) para Desempenho (`0751=30`), com LED roxo. O Ubuntu e o Avell Fan indicaram Desempenho nas verificações de 4 e 15 segundos. O processo da interface permaneceu ativo, os arquivos de estado do teclado e da barra não foram regravados e o Raindrop verde continuou sem interrupção visível.

### Editor de ventoinhas

Em 19 de dezembro de 2026, a interface do clone na V47 salvou T1 em 33% para CPU e 32% para GPU. Após restaurar os padrões de 30% e 35% separadamente, a abertura do JSON recuperou os dois ajustes. A comparação dos 32 níveis confirmou que apenas os dois valores de T1 mudaram. A simulação terminou sem solicitar senha. A sessão permaneceu em `idle`, tentativa zero.

Na tomada em Desempenho, duas consultas completas mostraram `0751/07c5/07c6/0741/0727=30/08/00/80/80` e o banco zerado. Esse conjunto permite os perfis nativos da V47 e diverge da base de bancada em quatro seletores. O editor manteve a aplicação bloqueada.

Pela aba **Ventoinhas**, o ciclo Desempenho → Balanceado → Economia → Desempenho produziu a sequência de LED roxo → azul → verde → roxo. O aplicativo registrou os três pedidos. Nas amostras estáveis, `0751` percorreu `30 → 20 → a0 → 30` e `07c5/07c6/0741/0727` permaneceram em `08/00/80/80`. No fim, o Ubuntu confirmou `performance`, o editor preservou T1 em 33% e 32%, a sessão continuou em repouso na tentativa zero e uma nova leitura confirmou os 96 bytes zerados. O observador leve não leu a tabela durante as trocas.

## Resultados da V48

A atualização dos três pacotes e a recarga sem reiniciar mantiveram os perfis nativos ativos. Em `07c5/0741=08/00`, o botão físico percorreu Balanceado, Economia e Desempenho na tomada. Na bateria, alternou entre Balanceado e Economia. Ao reconectar a fonte, Desempenho voltou a ficar disponível e foi selecionado automaticamente.

Após suspender e retomar na bateria, a coleta encontrou `08/80`. A reconexão manteve esse par. Em `08/80`, o ciclo pelo Avell Fan na tomada acompanhou o Ubuntu e o LED azul → verde → roxo. As 17 teclas mantiveram as quatro cores e a barra continuou no Raindrop verde.

### Proteções das curvas

O [ensaio de curvas com EC simulado](../storm570/tests/test-curvas.c) executa os manipuladores do módulo com memória e relógio simulados. A V47 já recusava os três estados nativos acima sem escrever. Em uma base diferente, quase compatível com M4T1, dois casos de teste chegaram a preparar e restaurar a tabela antes de recusar a ativação. Um tinha `0727=80` e o outro começava com CPU a 75 °C. O ensaio chamou o módulo diretamente, sem as verificações prévias da interface e da CLI.

A V48 verifica as duas temperaturas e confere os cinco seletores após a leitura do banco e antes da primeira escrita dos perfis manuais. Mantém as verificações durante a ativação. Os dois casos anteriores, leituras térmicas nulas e uma troca de modo durante a leitura terminaram sem escritas no EC simulado. Com base válida e `0741` em `00` ou `04`, o teste conferiu a imagem de 96 bytes, término de um minuto, parada após a primeira medição, interrupção por temperatura e erro de transporte após habilitar o banco. O estado de controle voltou à base em todos esses cenários.

A V48 não automatiza a passagem de um perfil nativo para Custom. Na sessão de referência do GX, o cliente enviou `IsCustomRun=true` em `LCHWOC/Control` e depois `OPERATING_CUSTOM_MODE` em `Fan/Control`. Para voltar a Economia, enviou `OPERATING_OFFICE_MODE` e depois `IsNormalRun=0`. O slot era 0 nos dois sentidos. O serviço informou M2T1 → M4T1 → M2T1, com mudanças também nos limites de potência informados para CPU e GPU.

As 40 leituras do EC confirmaram `a0/20/04/01/80 → 00/20/04/01/c0 → a0/20/04/01/80` em `0751/07c5/07c6/0741/0727`. Esse Custom difere da base de bancada Linux em `07c6` e `0741`. Em três coletas com leituras individuais, as janelas de alteração de `0751` e `0727` se sobrepõem nas cinco transições sem boost. A ordem das mensagens do cliente não determina a ordem das escritas no EC. A aplicação de curvas continua condicionada às verificações da base de bancada.

Na DSDT do NB004703, `INOU.ECRW` escreve um byte por chamada. O método `PMSC` dá prioridade a `CUME` (bit 6 de `0727`) ao classificar o perfil. Em simulação isolada, `0751/0727=a0/c0` foi classificado como Custom e `00/80` como Game. As duas ordens de mudança reproduzem as 796 leituras individuais das cinco transições limpas. A prioridade de leitura do AML não determina qual byte o GX escreve primeiro. O port mantém os perfis nativos separados da base de bancada.

## Resultados da V49

Em 19 de dezembro de 2026, a atualização no NB004703 com EC 1.14 instalou o Avell Fan `1.1+storm5`, o Avell Luz `0.2.0-1+storm3` e o DKMS `49-1+storm1`. O módulo instalado para `7.0.0-48-generic` coincidiu com a cópia do DKMS. A assinatura foi verificada com o certificado MOK cadastrado. A recarga da V48 para a V49 manteve `perfis_nativos=Y` e o perfil Desempenho, com Secure Boot ativo.

Na tomada, os botões de energia da aba **Ventoinhas** produziram o ciclo abaixo. A coleta registrou 50 amostras em cerca de dois minutos. A tabela mostra os estados após cada troca.

| Etapa | Avell Fan | Ubuntu | LED observado | `0751` |
| --- | --- | --- | --- | --- |
| Inicial | Desempenho | `performance` | Roxo | `30` |
| 1 | Balanceado | `balanced` | Azul | `20` |
| 2 | Economia | `power-saver` | Verde | `a0` |
| 3 | Desempenho | `performance` | Roxo | `30` |

Em cada clique, os botões ficaram indisponíveis durante o pedido e voltaram a responder na amostra seguinte. Todas as leituras mantiveram `07c5/07c6/0741/0727=08/00/80/80`, sem falha de leitura nem sessão de curva manual. O usuário confirmou que o teclado e a barra preservaram a iluminação. O PWM exibido é o comando solicitado pelo firmware.

### Cobertura de 08/00

A V49 aceita também `07c5/07c6/0741/0727=08/00/00/80` para as trocas nativas via Avell Fan e Ubuntu. A troca escreve somente em `0751`. Se os seletores mudarem entre as duas leituras, o driver cancela a operação antes de escrever. Desempenho continua restrito à tomada. As combinações `07c5/0741=00/00` e `40/00` continuam bloqueadas.

O EC simulado cobriu os ciclos na tomada e na bateria, a transição de `0741` nos dois sentidos entre as leituras e o bloqueio de curvas em perfis nativos. A interface GTK também passou por testes isolados com dados simulados. O novo estado permitido para perfis de energia não habilita o modo Custom.

O par `07c5/0741` permaneceu em `08/80` durante o ciclo físico da V49. O botão físico na V48 forneceu evidência de funcionamento em `08/00`. A troca pelo aplicativo nesse estado ainda precisa de confirmação no hardware. O diagnóstico `avell-fan curva diagnostico --observar 180` permite registrar os seletores sem forçar `0741`.

### Transação de Custom em memória

Em 19 de dezembro de 2026, o [ensaio transacional](../storm570/tests/test-transacao-custom.c) simulou Economia → Custom → Economia. Para repetir, execute `make -C storm570 verificar` na raiz do clone. O [controlador simulado](../storm570/tests/ec-curvas.h) usa memória e relógio virtual. A transição entre modos existe apenas no teste. As operações de curva e restauração usam as funções da V49 compiladas em espaço de usuário.

O teste parte de `0751/0727=a0/80` e chega a `00/c0`. Com `0727` primeiro, passa por `a0/c0` (Custom em PMSC). Com `0751` primeiro, passa por `00/80` (Game em PMSC). Na saída, desfaz as alterações em ordem inversa. Os dois caminhos completaram o ciclo nas quatro bases abaixo.

| Base simulada | `07c5/07c6/0741` iniciais | Resultado com pedido de curva |
| --- | --- | --- |
| GX em Office | `20/04/01` | Recusou a curva e preservou o banco ativo. Os 96 bytes de teste têm valores artificiais de 1 a 96 para revelar sobrescritas. |
| Linux de bancada | `20/00/04` | Após a entrada, aceitou T1 de CPU a 33% e GPU a 32% por 60 segundos virtuais. Restaurou o banco inicialmente zerado e os seletores antes de sair de Custom. |
| V47 após retomada | `08/00/80` | Recusou a curva e preservou o banco zerado. |
| V48 em ciclo nativo | `08/00/00` | Recusou a curva e preservou o banco zerado. |

Para cada ordem, o ensaio injetou quatro falhas distintas em cada tentativa de escrita dos ciclos normais (4, 196, 4 e 4 por base). Cobriu erro antes da escrita, erro após gravar, sucesso informado sem gravar e erro na leitura de confirmação. **Nos 1.664 casos isolados, toda a memória simulada voltou à imagem inicial.** Repetir a saída não produziu novas escritas.

Os testes adicionais cobriram parada antecipada, temperatura de 75 °C, falha de leitura térmica e alterações externas. O modelo preservou as leituras dos sensores e suspendeu a recuperação ao detectar uma alteração externa nos seletores ou no banco. Em falhas persistentes com alterações pendentes, bloqueou outra entrada. Quando a falha atingiu a restauração da curva ativa, foi necessário recuperar primeiro o banco e só então desfazer a mudança de modo.

O resultado demonstra a reversão nas condições simuladas. A ordem real do GX, os efeitos físicos e a resposta do firmware entre escritas continuam em aberto. A V48 permaneceu carregada durante o ensaio da V49.

### Limites da validação

- A recarga em sessão não cobre a inicialização da V49 no boot.
- As trocas na bateria e a retomada da suspensão foram verificadas em revisões anteriores.
- A aplicação de curvas temporárias e o retorno antecipado pela interface da V49 só foram exercitados com dados simulados. A passagem automática para Custom permanece fora do driver.
- A regressão da interface do C62 usou dados simulados.

A contribuição de GuilianoRangel usa GPL-3.0-or-later, com o módulo Linux sob GPL-2.0-or-later conforme os identificadores SPDX. O transporte WMI e o teclado tomam como referência os drivers Uniwill e ITE 8291 do [TUXEDO](../vendor/tuxedo-drivers/).
