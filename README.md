# Gerente Sentinela

Bot de alertas do Diego, antes chamado OURO-SENTINELA.
Somente monitoramento: **não executa ordens** e não é recomendação de investimento.

## O que ele faz

Procura, nos perpétuos USDT da Binance com volume acima de US$ 20 milhões em 24h
(top 20 por volume), um ponto de entrada com confirmação:

- **Divergência de RSI 14** (obrigatória): preço faz fundo mais baixo e o RSI
  faz fundo mais alto (long), ou preço faz topo mais alto e o RSI faz topo
  mais baixo (short).
- Mais pelo menos **2 de 3** confirmações: volume acima da média de 20,
  padrão de candle (martelo/engolfo de alta, estrela cadente/engolfo de baixa)
  e tendência do tempo gráfico maior a favor.

Só usa **candle fechado**, para o sinal não repintar.

## Dois modos

- **SCALP**: gráfico de 5 minutos, tendência no 15 minutos. Scan a cada 3 minutos,
  cooldown de 2 horas por moeda e lado.
- **SWING**: gráfico de 4 horas, tendência no diário. Checagem de hora em
  hora, cooldown de 24 horas por moeda e lado.

## O alerta no Telegram

Traz símbolo, lado (long/short), entrada no fechamento do candle, stop na
mínima/máxima do pivô com folga de ATR, alvos 2R e 3R, score e motivos.

## Como rodar

Variáveis de ambiente: `TELEGRAM_TOKEN` e `CHAT_ID`.
No Render: `pip install -r requirements.txt` e `python main.py`.
A rota `/` mostra se está ativo, último scan e contadores; `/health` é o
teste de vida.

## Voltar atrás

A versão antiga está no commit anterior deste repositório
(`613a581 Update main.py`). Para reverter, basta restaurar o `main.py`
daquele commit e fazer novo deploy.
