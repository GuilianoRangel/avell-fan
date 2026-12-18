# Perfis de fluidez do Ubuntu

[Projeto Avell STORM 570 TI](../../docs/STORM570.md) · [Perfis de referência](perfis/) · [Inicialização](inicializacao/)

Os scripts ajustam os recursos da sessão GNOME, acompanham a pressão de memória e ajudam a investigar travamentos no HDMI. O uso é opcional e independente dos pacotes de iluminação e desempenho.

## Antes de aplicar

- O ambiente testado usa Ubuntu 26.04.1, GNOME, Python 3, systemd com cgroups v2, `systemd-oomd` e `oomctl`. A interface de alertas usa PyGObject, GTK 4 e libadwaita. Para a coleta completa de CPU, use `mpstat` e `pidstat` do pacote `sysstat`.
- Os JSON de referência pertencem ao UID 1000. A CLI recusa perfis de outro UID. O [original](perfis/original.json) registra os valores do notebook de referência. Em outra instalação compatível, confira `id -u` e salve os valores locais com `./fluidez salvar minha-base` antes de mudar o perfil. Para voltar a esse registro, use `./fluidez aplicar minha-base`. O comando `restaurar` usa o original do projeto.
- Os perfis 05, 06 e 07 mantêm ativa a RTX 5070 Ti Laptop em `0000:02:00.0`, inclusive na bateria. Confirme a identificação da GPU antes de usar os arquivos de inicialização.

Execute os exemplos como usuário da sessão, sem prefixar a CLI com sudo. A partir da raiz do repositório, entre na pasta uma vez. Os comandos seguintes usam esse diretório.

```bash
cd storm570/perfis-fluidez
./fluidez estado
./fluidez listar
./fluidez comparar 06-oomd 07-cargas
```

| Perfil | Peso de CPU da sessão | Limiar de memória dos aplicativos | Proteção da sessão | Principais ajustes |
| --- | ---: | ---: | ---: | --- |
| [original](perfis/original.json) | 100 | sem limite | 0 | Referência do notebook |
| [01-cpu](perfis/01-cpu.json) | 400 | sem limite | 0 | Prioridade da sessão |
| [02-aplicativos](perfis/02-aplicativos.json) | 400 | 24 GiB | 0 | Limiar coletivo em app.slice |
| [03-sessao](perfis/03-sessao.json) | 400 | 24 GiB | 3 GiB | Memória protegida para a sessão |
| [04-kiro](perfis/04-kiro.json) | 400 | sem limite | 3 GiB | Exclusão do Kiro e alertas de memória |
| [05-video](perfis/05-video.json) | 400 | sem limite | 3 GiB | Perfil 04 com NVIDIA ativa |
| [06-oomd](perfis/06-oomd.json) | 400 | sem limite | 3 GiB | Perfil 05 com monitoramento de pressão verificado |
| [07-cargas](perfis/07-cargas.json) | 400 | sem limite | 3 GiB | Perfil 06 com limites separados para testes e builds |

O peso favorece a sessão gráfica quando há disputa por CPU. Todos os núcleos continuam disponíveis. O limiar flexível vale para o conjunto de processos em `app.slice`. Acima dele, o kernel pode desacelerar os aplicativos para recuperar memória. A proteção de memória é de melhor esforço. Os 3 GiB em `session.slice` e nos três grupos superiores representam um único orçamento hierárquico. Os grupos superiores incluem `user.slice`, compartilhado com outras sessões.

## Aplicar o perfil completo

```bash
./fluidez aplicar 07-cargas
./fluidez estado
```

A aplicação é imediata e pode pedir autenticação para propriedades de sistema. Para comparar com a etapa anterior, execute `./fluidez aplicar 06-oomd`. Consulte a [reversão](#reversão) para desfazer outras mudanças.

## 07-cargas · Testes e builds

O perfil herda o 06. O [monitor](cargas.py) examina os processos novos do usuário na sessão systemd, independentemente da pasta e da branch. A cada 100 ms identifica ferramentas conhecidas, confere a árvore de filhos e pede ao systemd um grupo transitório dentro de [fluidez.slice](inicializacao/fluidez.slice). Os limites abaixo valem para a soma das cargas, inclusive quando há projetos simultâneos.

| Recurso | Orçamento compartilhado |
| --- | --- |
| CPU | 400% de tempo de CPU, equivalente a 4 CPUs lógicas. Peso 25 na disputa |
| RAM | Desaceleração a partir de 8 GiB e teto de 12 GiB |
| Swap | Até 4 GiB |

O teto de RAM pode provocar o encerramento de processos do grupo de trabalho quando a recuperação de memória falhar. Os demais aplicativos continuam expostos à pressão global. O perfil também usa `ManagedOOMPreference=omit` para os grupos reconhecidos do Google Chrome e do WebStorm iniciado pelo lançador JetBrains local. Confira em `./fluidez estado` quais grupos estão protegidos. A exclusão vale para o oomd da sessão e não impede uma decisão do kernel.

A detecção cobre, entre outros, npm, pnpm e Yarn com scripts de teste ou build, Jest, Angular CLI, TypeScript, pytest, Make, CMake com `--build`, Ninja, Cargo e Go. A [classificação](cargas.py) depende do executável e dos argumentos. Tarefas muito curtas podem terminar antes da detecção, e a memória já alocada pode continuar contabilizada na origem. A cota de CPU não fixa a quantidade de workers. Servidores de desenvolvimento, outras sessões, serviços de sistema e contêineres com grupos próprios ficam fora da garantia.

Para limitar desde a primeira instrução ou executar um comando personalizado, use a CLI a partir da pasta do projeto desejado, com o 07 ativo. O exemplo considera o clone no caminho de referência.

```bash
~/workspace/avell-fan/storm570/perfis-fluidez/fluidez executar -- npm test
~/workspace/avell-fan/storm570/perfis-fluidez/fluidez executar -- npm run build
```

Para conferir os limites e as tarefas detectadas, use

```bash
systemctl --user status fluidez.slice
journalctl --user -b -u fluidez-cargas.service --no-pager -n 30
```

Com pressão da sessão a partir de 10% ou RAM disponível de até 3 GiB, o monitor registra até uma amostra por minuto no diário local. A amostra contém nomes curtos, PIDs, RAM residente e swap dos maiores consumidores do usuário, sem argumentos de linha de comando. O registro independe da resposta do GNOME. Os alertas do 06 continuam ativos.

### Cobertura com 4 e 8 workers

**Recomendação para este notebook — executar um projeto por vez com `maxWorkers: 4` no Jest.** O operador confirmou boa fluidez durante os testes de 17/12/2026. GNOME Shell, Chrome, WebStorm e Kiro mantiveram os mesmos processos principais. O kernel e o `systemd-oomd` não registraram encerramentos por falta de memória durante o ensaio.

Com o perfil 07 ativo, cada rodada começou dentro de `fluidez.slice` via `systemd-run --user --scope`. Nos dois projetos, `npm run test:cov` já fixava 4 workers. Para comparar com 8, usamos `npm test -- --coverage --maxWorkers=8`, preservando as demais opções de cobertura e separando os diretórios de saída. A cota compartilhada permaneceu em 400% nas seis rodadas. O kernel registrou períodos de limitação de CPU em todas elas.

| Rodada em ordem de execução | Workers | Tempo (s) | CPU média¹ | RAM pico (GiB) | Swap pico (GiB) | PSI pico² | Resultado |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Backend | 4 | 90,21 | 3,95 | 7,81 | 0,00 | 0,00% | 440 suítes concluídas |
| Backend, tentativa 1 | 8 | 33,58 | 3,70 | 8,00 | 2,27 | 10,41% | Interrompida após 78 suítes |
| Frontend | 4 | 101,74 | 3,65 | 8,00 | 0,86 | 2,50% | 377 suítes concluídas |
| Backend, tentativa 2 | 8 | 31,58 | 3,62 | 8,00 | 1,94 | 10,45% | Interrompida após 69 suítes |
| Frontend | 8 | 117,33 | 3,95 | 8,00 | 3,59 | 5,64% | 377 suítes concluídas |
| Backend, tentativa 3 | 8 | 121,80 | 2,85 | 8,00 | 3,24 | 30,41% | Interrompida após 228 suítes |

¹ CPU média em núcleos lógicos equivalentes, calculada pela variação de `usage_usec` dividida pelo tempo decorrido em microssegundos. RAM e swap são picos observados no grupo a cada 0,5 s, incluindo o saldo inicial de até 0,38 GiB de swap. O sistema já usava 20,88 GiB de swap antes da primeira rodada.

² Maior valor de `some avg10` em `memory.pressure` na sessão do usuário. O alerta do perfil acompanha outra medida, `full avg10`. O monitor temporário do ensaio parou apenas o teste ao detectar pressão na sessão na primeira tentativa, nos aplicativos na segunda e novamente na sessão na terceira. Os critérios de parada variaram entre tentativas. Esses cortes não fazem parte do perfil. Os tempos parciais não permitem estimar a duração de uma execução completa do backend com 8 workers.

O backend com 4 workers teve 7.308 testes aprovados e um ignorado. No frontend, as duas rodadas tiveram 5.521 aprovações e duas falhas de requisição cancelada, reproduzidas também em execução isolada com `--runInBand`. O frontend com 8 workers demorou 15,59 s a mais e usou mais swap. O limiar de 8 GiB acionou a recuperação de memória. Os tetos de 12 GiB de RAM e 4 GiB de swap não foram atingidos. A comparação vale para as cargas observadas e não garante que outras execuções terminem sem encerramentos.

## 06-oomd · Monitoramento da sessão

O perfil mantém todos os ajustes do `05-video` e sincroniza a política de pressão de memória da sessão. O systemd do sistema e o do usuário administram o mesmo grupo, visto como `user@1000.service` e como `-.slice`, respectivamente. Uma recarga do gerenciador do usuário podia remover a sessão da lista do oomd, conforme o [relato #43174 do systemd](https://github.com/systemd/systemd/issues/43174).

O perfil cria `/run/user/1000/systemd/user/-.slice.d/70-fluidez-oomd.conf` com `ManagedOOMMemoryPressure=kill`, limite de 50% e duração de 20 segundos. A pressão mede tempo de espera por memória (PSI), independentemente da porcentagem de RAM ocupada. Se necessário, o oomd pode encerrar outros grupos elegíveis. Os grupos protegidos do Kiro mantêm `omit`. A política de swap continua a do Ubuntu.

```bash
./fluidez estado
oomctl dump
```

Confira a linha `systemd-oomd sessão monitorada em 50.00% por 20s`. Em `Memory Pressure Monitored CGroups`, a entrada esperada é `/user.slice/user-1000.slice/user@1000.service`. A seção de swap pode permanecer vazia. Se a regra estiver instalada mas o grupo estiver ausente, `./fluidez aplicar 06-oomd` recarrega o gerenciador do usuário e verifica novamente. A opção `--oomd sim` ou `--oomd nao` de `criar` altera a regra herdada.

Em 16/12/2026, a sessão permaneceu registrada após duas recargas adicionais de `systemctl --user daemon-reload`. O Kiro e o serviço de alertas continuaram com os mesmos processos principais. A verificação de login foi executada na sessão aberta. Em 17/12, o login real confirmou o 07, o monitor de cargas e a proteção dos grupos principais. O auxiliar JCEF em escopo Chromium separado pode ficar sem proteção. Os testes isolados ficam em `teste-oomd.py`, `teste-inicio.py` e `teste-video.py`.

## Inicialização automática do 07-cargas

Clonar o repositório preserva as configurações do sistema. A configuração descrita aqui já está instalada no notebook de referência. As unidades e regras em [inicializacao](inicializacao/) usam o UID, a GPU e o caminho desse ambiente.

Em 16/12/2026, após o segundo travamento, a política da NVIDIA estava em `auto`. No primeiro teste de inicialização, o `gpu-manager` voltou a escrever `auto` após a regra do udev. O serviço de sistema passou a aplicar `on` depois dele. No boot seguinte, a GPU estava em `on` e `active`.

- No boot, `/etc/udev/rules.d/99-fluidez-05-video.rules` aplica `on` à GPU em eventos de adição ou associação ao driver. A regra considera o endereço, classe e IDs PCI da RTX deste notebook. Atua também na bateria e sem HDMI.
- O serviço de sistema `fluidez-nvidia.service`, habilitado em `graphical.target`, roda depois do `gpu-manager.service` e antes do GDM. Confere endereço, identificação e driver da GPU, aplica `on` uma vez e verifica a leitura de `on` e `active`. Uma falha aparece no diário sem impedir o login. Não há escrita contínua.
- O systemd lê os arquivos `40-fluidez-05-video.conf` nos diretórios de configuração de `user.slice`, `user-1000.slice` e `user@1000.service` em `/etc/systemd/system`. Eles definem um único orçamento hierárquico de proteção de 3 GiB.
- No login gráfico, `~/.config/systemd/user/fluidez-05-video.service` chama `fluidez iniciar` sem privilégios elevados. O nome da unidade foi preservado. O comando aplica o perfil `07-cargas`, incluindo as propriedades da sessão, a proteção do Kiro, os alertas e a verificação do registro no oomd. Se detectar alguma divergência no sistema, registra a falha sem solicitar senha. O serviço é de execução única. O estado `active (exited)` com `Result=success` é esperado.
- O [serviço da sessão](inicializacao/fluidez-05-video.service) usa `%h/workspace/avell-fan/storm570/perfis-fluidez/fluidez`. Mantenha o projeto nesse caminho ou ajuste a unidade de usuário e o atalho do GNOME se mover o clone. O monitor temporário de um ciclo de bloqueio é independente da inicialização automática.

Para verificar depois de entrar no Ubuntu

```bash
./fluidez estado
systemctl is-enabled fluidez-nvidia.service
journalctl -b -u gpu-manager.service -u fluidez-nvidia.service --no-pager
systemctl --user is-enabled fluidez-05-video.service
journalctl --user -b -u fluidez-05-video.service --no-pager
```

O resultado esperado é `07-cargas`, limites de cargas ativos, sessão monitorada em 50% por 20s, NVIDIA em `on` e `active`, proteção do Kiro ativa, CPUWeight 400 e MemoryLow 3 GiB nos quatro níveis.

### Reversão

`./fluidez aplicar 06-oomd` desativa o monitor de cargas e retira as regras adicionais do Chrome e WebStorm. Para retomar, use `./fluidez aplicar 07-cargas`. Ao criar perfis derivados, `--cargas sim` e `--cargas nao` selecionam o recurso.

A partir do 06, `./fluidez aplicar 05-video` remove a regra do perfil para o oomd durante a sessão atual. A lista de pressão poderá ficar vazia novamente. Para retomar o monitoramento, use `./fluidez aplicar 06-oomd`.

`./fluidez aplicar 04-kiro` altera a política da NVIDIA para `auto` na sessão atual. `./fluidez restaurar` repõe os valores originais em uso. Ambos mantêm a configuração de inicialização instalada. O boot reaplica o padrão, e uma reassociação do driver também reaplica `on`. Ao sair e entrar sem reiniciar, configurações de sistema alteradas manualmente podem permanecer vigentes. Nesse caso use `./fluidez aplicar 07-cargas` para restabelecer todas as propriedades.

Para remover a inicialização automática e restaurar o original, execute no terminal do usuário, sem prefixar o comando com sudo. A primeira linha apenas verifica os arquivos. A segunda faz a remoção e pode pedir a senha do Ubuntu.

```bash
./desativar-inicio --verificar
./desativar-inicio
```

Os arquivos de perfis, as medições e o histórico local ficam preservados.

## 05-video · NVIDIA e bloqueio automático

O perfil herda a proteção do Kiro, os alertas e os ajustes de CPU e memória de `04-kiro`. A única mudança é a política de energia PCI da RTX 5070 Ti Laptop em `0000:02:00.0`, identificada por `10de:2f18`. A política `on` impede a suspensão automática da GPU durante o uso do sistema. `auto` devolve a decisão ao driver. Os perfis anteriores usam `auto`, valor lido antes do teste. O programa confere a identidade da GPU, o driver e a leitura do kernel.

O GNOME continua livre para apagar as telas e bloquear a sessão. Na ativação em 15/12, o tempo de inatividade era 900 segundos e o atraso adicional do bloqueio era zero. A suspensão do notebook, o brilho, a frequência dos monitores e a política de energia do Avell permanecem iguais.

Nos travamentos de 15 e 16/12/2026, a thread KMS do GNOME aguardava o driver NVIDIA. Na segunda coleta, uma thread do driver ocupava quase toda uma CPU lógica, com 14 GiB de RAM disponíveis. Manter a GPU ativa é uma mitigação em teste. Não há confirmação de que a GPU tenha entrado em D3 quando ocorreu o bloqueio. O ajuste mantém a GPU acordada também na bateria e sem HDMI. Isso pode aumentar o consumo e a temperatura em repouso. A [documentação do kernel](https://docs.kernel.org/power/runtime_pm.html) descreve a política, e [um relato no repositório da NVIDIA](https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1246) apresenta uma experiência semelhante.

Para aplicar ou conferir, execute sem sudo. A escrita do atributo pode solicitar autenticação do Ubuntu.

```bash
./fluidez aplicar 05-video
./fluidez estado
```

Para voltar à gestão automática da GPU e manter o Kiro protegido, use `./fluidez aplicar 04-kiro`. A configuração PCI afeta o computador inteiro. O padrão de boot é `on` enquanto a inicialização automática estiver instalada. Novos perfis herdam a política da base ou aceitam `--video auto` e `--video on`.

### Verificação durante uma pausa

Com o trabalho salvo e o HDMI conectado, deixe ocorrer uma pausa normal de mais de 15 minutos. Confira se o Ubuntu exige autenticação no retorno e se ambos os monitores respondem. Um ciclo sem falha é um primeiro resultado. Não force ciclos sucessivos de energia.

A observação inicial é temporária e independente do perfil. Ela registra no diário local as mudanças do bloqueio e do estado de energia das telas, o estado da GPU e o tempo de suspensão PCI acumulado desde o boot. Encerra após o primeiro bloqueio e retorno, ao detectar a saída de `on` ou em até quatro horas. Não captura imagem nem eventos de entrada. Para iniciar uma observação e consultar os registros, execute

```bash
systemd-run --user --collect --unit=fluidez-ciclo-video /usr/bin/python3 "$PWD/ciclo-video.py"
journalctl --user -b -u fluidez-ciclo-video.service --no-pager
```

Se for necessário reiniciar após uma falha, troque `-b` por `-b -1`. Se o SSH ainda funcionar durante o travamento, `./coletar-tela` salva os dados de diagnóstico sem mudar o estado do vídeo. Os testes locais `python3 ./teste-video.py` simulam as trocas de perfil e a escrita PCI.

## Kiro e avisos de memória

Em 15/12/2026, o diário do Ubuntu registrou três encerramentos de grupos do Kiro pelo `systemd-oomd`, às 10h13, 11h05 e 12h07. O limite local era de 50% de pressão de memória por mais de 20 segundos no gerenciador da sessão. Duas ocorrências antecederam o ajuste de 24 GiB. O último grupo do Kiro atingiu pico de 24 GiB e 7,4 GiB de swap. Essas medidas incluem processos executados pelo editor no mesmo grupo.

O perfil `04-kiro` preserva o peso de CPU e a proteção de memória da sessão. Remove o limiar coletivo de 24 GiB e configura `ManagedOOMPreference=omit` nos grupos `app-kiro-*.scope` e `app-gnome-kiro-*.scope` por meio de arquivos temporários no systemd do usuário. A [regra do systemd](https://man7.org/linux/man-pages/man5/systemd.resource-control.5.html) vale para a seleção por pressão de memória neste Ubuntu, onde o grupo monitorado e os grupos do editor têm o mesmo dono. Pode transferir a pressão para outros aplicativos. Ainda há risco de travamento, falha interna ou encerramento pelo kernel em falta extrema de memória.

Abra pelo menu do Ubuntu. Com o editor aberto, confira se o grupo aparece como `protegido` em `./fluidez estado`. Um Kiro iniciado dentro do grupo de outro aplicativo pode não estar coberto. Para que um teste pesado não compartilhe a proteção do editor, prefira um terminal externo independente.

O serviço temporário `fluidez-alerta-memoria.service` observa a cada segundo a pressão de memória da sessão (PSI full, média de 10 segundos) e a RAM disponível no sistema. O primeiro aviso ocorre com 10% de pressão ou até 3 GiB disponíveis. O alerta aumenta com 35% ou até 1 GiB. Em pressão contínua o aviso pode se repetir após 2 minutos. Salve seu trabalho e pause a tarefa pesada se possível. A notificação depende da resposta do ambiente gráfico. O serviço não encerra processos nem aguarda confirmação para impedir uma decisão do kernel.

```bash
./fluidez aplicar 04-kiro
./fluidez estado
journalctl --user -u fluidez-alerta-memoria.service -b --no-pager
```

Voltar ao original ou aos perfis 01 a 03 remove a regra temporária e para os avisos. Perfis novos herdam a opção da base, que pode ser alterada com `--kiro sim` ou `--kiro nao`. O perfil 04 é salvo em disco. Os perfis 05, 06 e 07 também incluem essa proteção.

## Aplicar e voltar

Cada comando abaixo funciona de forma independente. Para restaurar os valores originais das propriedades gerenciadas, use

```bash
./fluidez restaurar
```

Para selecionar qualquer etapa salva, substitua o nome no comando

```bash
./fluidez aplicar 04-kiro
```

Os arquivos ficam salvos. As trocas manuais de perfil são temporárias. A inicialização aplica o padrão definido acima. Ao encerrar a sessão, parte das propriedades também pode ser redefinida. Confira com `estado` e reaplique o perfil desejado. A alteração dos grupos superiores ao entrar ou sair de `03-sessao` pode pedir autenticação. A restauração repõe os valores efetivos, inclusive por meio de ajustes temporários do systemd.

O programa confere os valores no kernel e tenta desfazer mudanças em caso de falha. Se aparecer “Reversão incompleta”, consulte `estado` e reaplique o perfil desejado. Para definir um novo limiar, aguarde até haver mais de 1 GiB de folga abaixo dele.

## Comparar durante uma atividade real

1. Com o perfil desejado ativo, inicie a medição em outro terminal pouco antes da atividade.
2. Observe o cursor no HDMI e na tela interna. Anote a percepção e o tempo de conclusão da atividade.
3. Após a medição, aplique outro perfil e repita com a mesma tarefa, duração, alimentação, telas e aplicativos abertos. Compare etapas consecutivas para isolar cada mudança.

```bash
./fluidez medir 120 --rotulo cobertura
./fluidez resultados
```

Durante a medição, Ctrl+C descarta a amostra e libera a troca de perfil. Os relatórios em `medicoes/` registram RAM mínima disponível e pico dos aplicativos em MiB. Mem% e IO% mostram o tempo de bloqueio global por memória e entrada/saída (PSI full). CPU espera% mede o tempo em que alguma tarefa da sessão esperou por CPU (PSI some). High conta eventos do limiar de memória. “Sem aviso” indica ausência de alertas de atraso do libinput na consulta ao diário. A ferramenta não mede diretamente a latência do cursor ou a exibição dos quadros.

## Criar uma etapa

Exemplo opcional para testar peso 300 mantendo as demais propriedades do perfil do Kiro. Criar o arquivo mantém o perfil atual ativo.

```bash
./fluidez criar 08-peso300 --base 04-kiro --peso 300
./fluidez comparar 04-kiro 08-peso300
```

Também existem as opções `--limiar-gib 24`, `--limiar-gib livre` e `--protecao-gib 3`. Para registrar valores já ajustados manualmente, use `./fluidez salvar nome-novo`. Se dois arquivos contiverem valores idênticos, o programa identifica o primeiro da lista. Os arquivos em `perfis/` são somente leitura e o programa rejeita sobrescritas. Confira o original com `sha256sum -c original.sha256`.

Swap, perfis de energia do Avell e configurações de projetos ficam fora destes perfis.

## Histórico de alertas

O [modelo do atalho](inicializacao/br.local.Fluidez.desktop.in) usa `@FLUIDEZ@` como marcador do caminho absoluto. Para cadastrar o histórico no GNOME no caminho de referência, execute dentro de `perfis-fluidez/`.

```bash
mkdir -p ~/.local/share/applications
sed "s|@FLUIDEZ@|$PWD|g" inicializacao/br.local.Fluidez.desktop.in > ~/.local/share/applications/br.local.Fluidez.desktop
```

Procure **Fluidez — Alertas de memória** no menu do Ubuntu. A janela mostra uma leitura atual e até 50 alertas reais, do mais recente para o mais antigo, enquanto estiverem no diário do usuário. Use o botão de atualizar para obter uma nova leitura. Também é possível consultar o histórico no terminal.

```bash
./fluidez alertas
```

O monitor solicita ao GNOME que mantenha a notificação após o clique e a associa ao aplicativo de histórico. Use **Super + V** para consultar as notificações. Mesmo se o aviso sair do painel ou o monitor for desativado, o registro continua acessível pelo menu até o Ubuntu limpar as respectivas entradas do diário. Os avisos de teste ficam fora do histórico.

## Testes e arquivos locais

Na raiz do repositório, rode `make -C storm570 verificar-fluidez` para conferir a soma SHA-256, os scripts de shell e as simulações de troca, falha, reversão e login. O alvo também faz parte de `make -C storm570 verificar`. Os testes usam perfis de referência e dispensam uma GPU real ou acesso à sessão.

As medições em `medicoes/`, os registros em `diagnosticos/`, a trava, os backups e novos perfis pessoais ficam fora do Git. Faça uma cópia desses dados antes de apagar o clone ou limpar arquivos ignorados. O [coletor](coletar-tela) grava informações sobre processos e eventos do sistema. Revise o conteúdo antes de compartilhá-lo.
