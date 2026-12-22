# Robô de Day Trade — WIN e WDO (B3)

Contexto do projeto, decisões já tomadas e próximos passos. Leia este arquivo antes de qualquer tarefa.

## Objetivo

Robô de day trade automatizado para **mini índice (WIN)** e **mini dólar (WDO)** na B3, com um painel web onde o usuário:

- configura o dia (ativo, contratos, meta de ganho, limite de perda);
- clica em **Iniciar** e acompanha o robô entrando e saindo em tempo real;
- pode **Pausar** (não abre novas entradas, mantém a posição) ou **Zerar e parar** (fecha tudo na hora).

Tudo controlado e assistido. Sem Telegram: o acompanhamento é pela tela.

## Stack e ambiente

- Linguagem: **Python**. Back-end: **FastAPI**. Painel web acessível pelo navegador (PC ou celular).
- Desenvolvimento no **macOS** (VS Code).
- Conexão com a bolsa via **MetaTrader 5**. A biblioteca `MetaTrader5` para Python e o próprio terminal MT5 **só rodam no Windows** (64 bits). A parte que fala com o MT5 roda numa VPS Windows (preferível, fica ligada o pregão todo) ou numa máquina virtual Windows. O restante (estratégia, backtest, painel) deve rodar e ser testável no Mac.
- Projetar a conexão com a corretora atrás de uma interface (ex.: `BrokerAdapter`) com pelo menos duas implementações: **simulada** (para desenvolver e testar no Mac) e **MT5** (produção).

## Padrões de código

Segue os padrões da EchoHarbor/git (`../../CLAUDE.md` e `../../CODING_STANDARDS.md`). Os utilitários internos (`timezone_now`, `ValidatedModel`, `NotEmptyString`, `BaseRepository`, `DBManager`, `ManagedAsyncSession`) foram recriados em `robo/core` e `robo/db`, sem depender dos pacotes da empresa. Exceção: sem `ORJSONResponse`, que está obsoleto no FastAPI atual.

## Como rodar

```bash
docker compose up -d --wait          # Postgres próprio na porta 55433 (bancos trade e trade_test)
cp .env.example .env                 # só na primeira vez
uv sync
uv run alembic upgrade head
uv run uvicorn robo.main:app --reload
uv run pytest
```

Painel em http://localhost:8000 (HTML + JS em `web/`, gráfico com lightweight-charts guardado em `web/vendor`). API documentada em http://localhost:8000/docs. Tempo real em `ws://localhost:8000/robot/ws`. `SIM_SPEED` no `.env` controla a velocidade do mercado simulado (60 = um pregão em ~9 min).

## Backtest (fase 2)

```bash
uv run python -m robo.cli.backtest simular --ativo WIN --dias 250        # histórico simulado em data/
uv run python -m robo.cli.backtest otimizar --arquivo data/sim_WIN_M1.csv --ativo WIN
```

- Usa o mesmo motor, gestor de risco e corretora simulada do robô ao vivo. Cada candle vira um caminho de 4 ticks (abertura → extremo mais perto → outro extremo → fechamento); stop executa no preço dele com 1 tique de escorregamento; alvo só executa se o preço passar 1 tique dele.
- Aceita CSV do MT5 (Exibir → Símbolos → Barras, `WIN$N`/`WDO$N`, 1 ou 5 min) e do TradingView. Candles maiores que 5 min são recusados.
- Otimizador: estratégias × filtros → saídas (stop, parcial, alvo final, stop móvel) → meta/limite, sempre escolhendo nos primeiros 2/3 do período; o top 5 (uma por família) precisa lucrar também no último 1/3, com no mínimo 30 operações. Relatório em `reports/`.
- Já verificado: em mercado 100% aleatório nenhuma estratégia ganha (sem viés de olhar o futuro). O simulador tem fases de tendência, então em dados simulados as estratégias de tendência sempre vencem: só serve para testar a ferramenta.

### Fontes de histórico pesquisadas (2026-12-22)

- **MT5 da Genial:** melhor opção gratuita; exporta CSV sem programar.
- **TradingView (WIN1!):** exportar dados do gráfico só em plano pago; limite de barras por plano (5 mil no grátis, 10 mil no Essential/Plus, 20 mil no Premium, 40 mil no Ultimate), o que dá uns 6 meses de 5 min no Premium. Os termos de uso licenciam os dados só para exibição e proíbem uso automatizado: não usar como fonte principal.
- **B3 grátis:** só cotações diárias e ~10 dias de negócios. Histórico intraday completo só pago (UP2DATA ou distribuidores).
- **Ideias do TradingView (tag brasil):** quase só opiniões e previsões; nenhum setup completo e testável para WIN/WDO.

## Corretora

- Escolhida: **Genial Investimentos**, com MT5 para B3.
- Corretagem zero em WIN/WDO exige adesão ao **RLP** e ao menos uma ordem por mês pela plataforma. Emolumentos da B3 continuam sendo cobrados.
- Não há mensalidade listada para o MT5 no site.
- Ativação do MT5: app → Menu → Renda Variável → Plataformas → MetaTrader 5 → contratar. Link de instalação e senha chegam por e-mail em até 24h.
- Robôs em MQL5 (Expert Advisors) são permitidos, segundo a ajuda da Genial.

**Pendências a confirmar com a Genial:**

1. Existe conta **demo** de B3 no MT5?
2. A integração por **Python** (biblioteca `MetaTrader5`) é permitida? Se não for, plano B: um Expert Advisor em MQL5 faz a ponte com o back-end Python.

## Especificações dos contratos

| Ativo | Valor do ponto (por contrato) | Variação mínima (tique) | Valor do tique |
|---|---|---|---|
| WIN | R$ 0,20 | 5 pontos | R$ 1,00 |
| WDO | R$ 10,00 | 0,5 ponto | R$ 5,00 |

## Regras de risco (valores iniciais, todos configuráveis no painel)

- Meta de ganho diária: **R$ 200**.
- Limite de perda diária: **R$ 200** (permitir configurar diferente da meta).
- Contratos: **2**, com **parcial de 1** no primeiro alvo e stop do restante movido para o preço de entrada. Opção futura: 4 contratos com parcial de 2.
- O cálculo das travas usa **resultado realizado + resultado da posição aberta**.
- Ao bater meta ou limite: zera a posição, trava o robô e bloqueia o Iniciar até o próximo pregão. Sem "só mais uma".
- As travas ficam no **back-end**, não na tela. Se o navegador fechar ou a internet cair, continuam valendo.
- Extras previstos: horário máximo para abrir posição, zeragem automática antes do fim do pregão, limite de operações por dia.
- Todo stop por operação deve caber várias vezes no limite diário. Exemplo: WIN, 2 contratos, stop de 150 pontos = R$ 60 por stop, cerca de 3 stops por dia.

## Estratégia

- Ponto de partida: **cruzamento de médias móveis no gráfico de 5 minutos**, que o usuário já usava.
- Pares candidatos: 9/21 (exponenciais), 5/20, 20/50.
- Filtros candidatos: só operar a favor de uma média longa (ex.: 200), evitar abertura e horário de almoço, exigir preço do lado certo da VWAP.
- Outros setups clássicos a testar depois: rompimento da faixa de abertura, pullback na VWAP ou média em tendência, reversão em extremos de volatilidade.
- **Nenhuma estratégia vai para conta real sem backtest.** Avaliar por: taxa de acerto, ganho médio vs. perda médio, pior sequência de perdas, rebaixamento máximo e resultado líquido **já descontando** custos e escorregamento. Acerto alto sozinho não significa lucro.

## Arquitetura

1. **Dados**: candles e ticks do MT5, mais histórico salvo localmente para backtest.
2. **Motor de estratégia**: regras objetivas de entrada, stop e alvo.
3. **Gestor de risco**: separado da estratégia, com poder de veto sobre qualquer ordem.
4. **Executor**: envia ordens com stop já anexado.
5. **Painel web**: configuração do dia, botões, gráfico com marcações de entrada e saída, posição atual, resultado aberto e do dia, barra até a meta e até o limite, histórico das operações do dia com motivo de cada entrada.
6. **Logs** de todas as decisões e ordens.

## Fases

1. Protótipo do painel com **mercado simulado** (roda no Mac, sem corretora), testando Iniciar, Pausar, Zerar e as travas.
2. **Backtest** das médias móveis (todas as combinações, com e sem filtros e parciais) em alguns anos de dados reais de WIN e WDO extraídos do MT5. Gerar ranking (top 5) com validação fora da amostra. O usuário liberou (2026-12-22) que o backtest também proponha novos valores de meta, limite de perda, stop e saídas; o limite de perda continua amarrado a 1–2% do capital, e a decisão final dos valores é dele.
3. Conectar ao MT5 em **conta demo**. Ao reiniciar, o adaptador MT5 precisa reconhecer posição e ordens que já estão na corretora (no simulado, a posição some com o processo e a operação é encerrada no log).
4. **Semiautomático** opcional (robô sinaliza, usuário aprova na tela).
5. Automático em conta real com 1 a 2 contratos e limites apertados.

## Ideias para depois (avaliar com backtest)

### Deixar correr em movimento forte (trailing stop) — pedido em 2026-12-21

Quando a operação estiver a favor e o mercado em forte subida ou descida, não sair no alvo: manter a posição e ir subindo o stop (ou descendo, na venda) atrás do preço, travando lucro, até o movimento perder força.

Sugestões a comparar no backtest:
- Aplicar só no contrato que sobra depois da parcial: o primeiro sai no alvo, o segundo corre com stop móvel.
- Formas de mover o stop: mínima/máxima do candle anterior de 5 min; distância fixa em pontos; distância proporcional à volatilidade (ATR); abaixo da média rápida (9).
- Como definir "movimento forte": médias abrindo distância, candles grandes a favor, preço longe da VWAP, ATR acima do normal.
- Saída também no cruzamento contrário das médias, o que vier primeiro.

Ponto de atenção: conflita com a trava da meta diária, que hoje zera a posição ao bater R$ 200 somando o resultado aberto. Opções: manter a regra como está; ou, ao bater a meta com posição a favor, travar novas entradas mas deixar a posição correr com o stop garantindo pelo menos a meta.

## Avisos

- Day trade envolve risco de perda. Este projeto é uma ferramenta, não recomendação de investimento.
- Lucro de day trade é tributado em 20% (IR).
- Capital: a perda diária idealmente fica entre 1% e 2% do capital da conta. Margem exigida pela corretora não é capital.

## Preferências do usuário

- Respostas em português, simples e práticas, sem jargão desnecessário.
- Trabalho iterativo: validar cada etapa antes de avançar.
