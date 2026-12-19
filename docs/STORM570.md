# Avell Fan no STORM 570 TI

Esta variante atende ao **Avell 570 TI, placa STORM 570 TI, SKU NB004703, EC 1.14**. A referência de hardware usa Ubuntu 26.04.1 amd64, kernel 7.0.0-48-generic e Secure Boot ativo com a chave local do DKMS cadastrada. Outros kernels e revisões ainda precisam de validação.

O aplicativo identifica o modelo pelo DMI. No STORM, usa a telemetria de `avell570` e os perfis de `avell-storm570` publicados pelo [módulo WMI V47](../storm570/driver/storm570_wmi.c). As ventoinhas ficam sob controle do firmware no uso diário. Para o C62 LIV, continuam disponíveis o serviço, o editor de curvas e o driver originais do [Avell Fan](../README.md).

A [validação da V47](#resultados-da-v47) usou a interface do clone e o módulo recarregado na sessão. **A carga automática da V47 após reiniciar o Ubuntu ainda precisa de validação.**

## Começar sem alterar o notebook

Com o módulo V46 ou V47 já carregado e os perfis nativos habilitados, rode na raiz do clone, sem sudo.

```bash
./avell-fan status
./avell-fan curva estado
./avell-fan-gui
```

No STORM, `./testar.sh` sem argumentos faz a mesma leitura de `status`. Se o driver estiver ausente, instale a variante correta antes de prosseguir. O painel mostra temperaturas de CPU e GPU, PWM solicitado em porcentagem e o histórico dos últimos cinco minutos. A conversão dos contadores para RPM ainda não foi calibrada.

## Pacotes para Ubuntu amd64

**Use apenas a variante STORM neste modelo.** O instalador e o pacote genéricos usam outro controlador WMI. O pacote de interface STORM declara conflito com `avell-fan`. Se já houver uma instalação manual em `/usr/local` ou um serviço legado em execução, confira a migração antes de remover pacotes. Quem já tem o driver e o Avell Luz pode testar a interface diretamente pelo clone.

Com Git, Make, dpkg-dev e os cabeçalhos correspondentes ao kernel, gere os três pacotes sem sudo. O módulo precisa da API de `platform_profile` do kernel de referência.

```bash
./packaging/build-storm570.sh
cd dist/storm570
sha256sum -c SHA256SUMS
sudo apt install ./avell-storm570-dkms_47-1+storm1_amd64.deb ./avell-luz_0.2.0-1+storm1_amd64.deb ./avell-fan-storm570_1.1+storm3_amd64.deb
```

Revise a transação do APT. Em uma instalação com o pacote genérico anterior, o APT propõe removê-lo e substituir sua interface pela variante STORM. O pacote `python3-gi-cairo` é necessário para desenhar o gráfico. O DKMS compila o módulo para a máquina de destino. Com Secure Boot, confirme a assinatura e o cadastro da chave antes de depender da carga no próximo boot. A instalação não substitui o módulo já carregado. Após inicializar, confira o vínculo antes de testar os controles.

```bash
dkms status -m avell-storm570
modinfo -F signer storm570_wmi
cat /sys/module/storm570_wmi/version
cat /sys/module/storm570_wmi/parameters/perfis_nativos
powerprofilesctl list
avell-fan status
```

O esperado é versão 47, parâmetro `Y` e driver de plataforma `platform_profile`. O pacote da interface não instala o serviço de controle legado, módulos TUXEDO ou regras de sessão. Para remover só a interface, use `sudo apt remove avell-fan-storm570`. Os pacotes `avell-luz` e `avell-storm570-dkms` podem ser removidos separadamente. A remoção do DKMS só se reflete no módulo em memória após descarregamento ou novo boot.

### Testar só o DKMS V47 com a interface do clone

Na raiz do clone, com o Avell Luz já instalado, gere e instale apenas o módulo.

```bash
(cd storm570 && sh empacotamento/gerar-dkms.sh)
(cd storm570/artefatos/pacotes && sha256sum -c avell-storm570-dkms_47-1+storm1_amd64.deb.sha256)
sudo apt install ./storm570/artefatos/pacotes/avell-storm570-dkms_47-1+storm1_amd64.deb
dkms status -m avell-storm570
modinfo -F version storm570_wmi
modinfo -F signer storm570_wmi
cat /sys/module/storm570_wmi/version
```

O `modinfo` consulta a versão no disco. O sysfs mostra a versão em execução, que pode continuar em 46 até a recarga ou o próximo boot. Aguarde o fim de qualquer ensaio de ventoinhas antes de recarregar. Abra a interface atualizada do clone para reconhecer a V47.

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

## Curvas temporárias no clone

Os testes de bancada validaram duas curvas independentes, com 16 pontos por canal, em sessões temporárias. A prévia abaixo funciona sem escrita no controlador.

```bash
./avell-fan curva aplicar storm570/perfis-linux/M4T1-GPU30-T1-35.json --piso-cpu 40 --minutos 1 --simular
```

A aplicação física exige acompanhamento em repouso, base compatível e autorização para a escrita. Sem `--simular`, o prazo de 1 a 5 minutos é controlado pelo módulo. A CLI verifica a base, acompanha a tentativa e verifica o retorno ao firmware. Consulte `./avell-fan curva estado` e use `./avell-fan curva automatico` para solicitar o retorno antecipado. Se o controlador recusar a base ou indicar recuperação pendente, interrompa o ensaio. O estado de energia do uso diário pode ser incompatível com o da bancada. Os registros ficam em `storm570/logs/linux/novos/`, fora do Git.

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

### Validações pendentes

- Conferir a carga automática da V47 após uma inicialização completa, seguindo as verificações da [seção de pacotes](#pacotes-para-ubuntu-amd64). Verificar o perfil inicial antes de acionar o botão.
- Testar a instalação conjunta dos três pacotes da variante STORM no NB004703.
- Verificar a interface original em um C62 físico. Os testes do C62 nesta revisão usam dados simulados.

A contribuição de GuilianoRangel usa GPL-3.0-or-later, com o módulo Linux sob GPL-2.0-or-later conforme os identificadores SPDX. O transporte WMI e o teclado tomam como referência os drivers Uniwill e ITE 8291 do [TUXEDO](../vendor/tuxedo-drivers/).
