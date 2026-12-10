# ThreadPulse

**Radar de intenção bilíngue (PT-BR / EN) com alertas no Discord.**
O ThreadPulse procura posts recentes de pessoas pedindo ajuda ("alguém recomenda uma alternativa ao Linktree?", "need a Discord bot for my stream"), descarta o ruído e manda para um canal do Discord só o que vale uma resposta. Quem responde é você.

> **Só escuta.** O ThreadPulse nunca posta, comenta, curte ou manda DM. Ele lê, filtra e prioriza. A resposta é sempre humana (*human-in-the-loop*).

```
 Bluesky ─┐                                   ┌─► #radar-ptbr  (embed [PT-BR])
 Reddit* ─┼─► coletar ─► deduplicar ─► triagem ─► priorizar ─┤
 replay  ─┘    (HTTP c/     (SQLite)   (perfil +   (score,    └─► #radar-en    (embed [EN])
               rate limit)             intenção −  limite por
                                       negativas)  execução)
```
\* Reddit: veja [Sobre o Reddit](#sobre-o-reddit-dezembro2026).

---

## Por que não é "só um alerta de palavra-chave"

| | Alerta comum | ThreadPulse |
|---|---|---|
| Critério | qualquer ocorrência da palavra | **perfil** (quem é) + **intenção** (o que precisa) − **lista negativa** |
| `site` | casa com "website", "parasite"… | palavra inteira, sem acento, sem maiúsculas |
| Idiomas | um filtro genérico | **instâncias independentes** (PT-BR e EN) com buscas, dicionários, negativas e canal próprios |
| Prioridade | ordem de chegada | **pontuação** explicada no próprio alerta ("por que casou") |
| Vagas, "for free", concorrentes | chegam junto | descartados antes de chegar |
| Entrega | e-mail/painel | **Embed rico no Discord** com link direto para responder |

## Sobre o Reddit (dezembro/2026)

O briefing original previa RSS/JSON público do Reddit. Essas portas fecharam em 2026:

- **JSON sem login:** responde 403 desde o fim de maio/2026;
- **RSS:** desligado em meados de novembro/2026 (hoje responde *Not Found*);
- **API:** novos pedidos de acesso encerrados em 31/10/2026; o acesso público restante acaba em março/2027 (migração para o Developer Platform, que roda *dentro* do Reddit e não serve para escuta externa).

Por isso a arquitetura é **multi-fonte**: o motor de regras, o banco e o Discord não sabem de qual rede veio o post. A fonte ao vivo padrão é o **Bluesky**: busca gratuita, filtro nativo de idioma e uma comunidade grande de criadores brasileiros. O coletor do Reddit (RSS e JSON) continua no código, testado com fixtures no formato real, mas fica **desativado** (`collectors.reddit.enabled: false`). Se ele for ligado sem uma rota que funcione, para no primeiro 403 e explica o motivo no log, sem insistir.

## Estrutura

```
threadpulse/
├── config.yaml                  # instâncias, fontes, dicionários e pesos (sem segredos)
├── .env.example                 # nomes das variáveis secretas
├── pyproject.toml               # pacote instalável → comando `threadpulse`
├── src/threadpulse/
│   ├── cli.py                   # run / explain / check-config / test-webhook / stats
│   ├── config.py                # leitura + validação com mensagens precisas
│   ├── matching.py              # compilador de termos + motor de pontuação
│   ├── pipeline.py              # coletar → deduplicar → avaliar → notificar → gravar
│   ├── storage.py               # SQLite (dedup, histórico, retenção)
│   ├── http.py                  # timeouts, retry, backoff, rate limit por host
│   ├── models.py · textutils.py · i18n.py
│   ├── collectors/
│   │   ├── base.py              # contrato para novas fontes
│   │   ├── bluesky.py           # fonte ao vivo (senha de app ou anônimo)
│   │   ├── reddit.py            # legado: RSS/JSON (desativado)
│   │   └── replay.py            # posts de um JSON local (demo/calibração)
│   └── notifiers/
│       ├── discord.py           # embeds + rate limit + allowed_mentions
│       └── console.py           # saída do --dry-run
├── examples/
│   ├── sample_posts.json        # 11 posts de exemplo para a demo offline
│   └── github-actions-commit-state.yml
├── tests/                       # pytest, sem rede
└── .github/workflows/
    ├── threadpulse.yml          # agendamento + cache do SQLite
    └── tests.yml                # CI
```

## Começando (5 minutos)

```bash
git clone https://github.com/AdrianSantosBFX/threadpulse && cd threadpulse
python -m venv .venv
# Linux/macOS: source .venv/bin/activate   ·   Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 1) Demo sem rede nem credenciais
threadpulse run --dry-run --replay examples/sample_posts.json

# 2) Segredos
cp .env.example .env        # Windows: copy .env.example .env
#    preencha DISCORD_WEBHOOK_PTBR, DISCORD_WEBHOOK_EN, BLUESKY_HANDLE, BLUESKY_APP_PASSWORD

# 3) Conferir tudo
threadpulse check-config
threadpulse test-webhook -i pt-br

# 4) Coleta real, só no terminal
threadpulse run --dry-run

# 5) Valendo
threadpulse run --once
```

**Webhook do Discord:** canal → Editar canal → Integrações → Webhooks → Novo webhook → Copiar URL. Crie um canal por instância (ex.: `#radar-ptbr` e `#radar-en`).

**Senha de app do Bluesky:** bsky.app → Configurações → Privacidade e segurança → Senhas de app. Use uma senha de app, **nunca** a senha da conta: ela é revogável e não dá acesso a DMs.

## Comandos

| Comando | O que faz |
|---|---|
| `threadpulse run --once` | uma execução (cron / Actions) |
| `threadpulse run --dry-run` | coleta de verdade, imprime no terminal, não envia nem grava |
| `threadpulse run --loop --interval 20` | fica rodando a cada 20 min (Ctrl+C sai) |
| `threadpulse run -i en` | só uma instância |
| `threadpulse run --dry-run --ignore-seen` | reavalia posts já vistos (para calibrar regras) |
| `threadpulse run --replay arquivo.json` | usa posts de um arquivo em vez das redes |
| `threadpulse explain -i pt-br --text "..."` | mostra, termo a termo, por que um texto passa ou não |
| `threadpulse check-config` | valida config, segredos e coletores |
| `threadpulse test-webhook -i pt-br` | manda um embed de teste |
| `threadpulse stats` | resumo do banco: alertas, descartes, últimas execuções |

Códigos de saída: `0` ok · `1` configuração · `2` nada coletado e houve erros (bloqueio/credencial).

## Configuração (`config.yaml`)

Cada **instância** tem fontes, regras e canal próprios:

```yaml
instances:
  - id: pt-br
    label: PT-BR                 # aparece como [PT-BR] no alerta
    language: pt                 # filtro de idioma da busca + guarda de idioma
    webhook_env: DISCORD_WEBHOOK_PTBR   # NOME da variável, nunca a URL
    color: "#22C55E"
    sources:
      bluesky: { lang: pt, queries: [linktree, site pessoal, bot discord] }
    rules:
      must_match:                # camada Perfil — precisa de ≥1 termo de cada grupo
        - name: perfil
          weight: 2
          terms: [streamer, twitch, ilustrador*, dev indie]
      intent_keywords:           # camada Intenção — termo: peso
        alternativa ao linktree: 4
        bot ... servidor: 3
      signal_keywords: { "?": 1, alguem recomenda: 2 }   # somam até signal_cap
      penalty_keywords: { tutorial: 1, lancei: 2 }       # tiram pontos
      negative_keywords: [de graca, clt, vaga, faco sites]  # descartam na hora
```

### Sintaxe dos termos

Tudo é comparado **sem maiúsculas e sem acento** (`configuração` = `configuracao`). Hífen, espaço e `_` são equivalentes.

| Termo | Casa com | Não casa com |
|---|---|---|
| `site` | "meu site novo" | "website" |
| `stream*` | streamer, streaming | livestream |
| `*stream*` | livestream, streamer | — |
| `bot ... servidor` | "bot pro meu servidor" (até `max_gap_words` palavras no meio) | "bot" e "servidor" em frases distantes |
| `boas vindas` | "boas-vindas" | — |
| `re:\bbots?\b` | regex sobre o texto normalizado | — |

### Como a pontuação funciona

```
score = Σ perfil (peso do grupo × 1,5 se estiver no título)
      + Σ intenção (peso × 1,5 se estiver no título)
      + min(Σ sinais, signal_cap)
      − Σ penalidades
```

O post vira alerta se: não está velho (`max_age_hours`), não é NSFW nem reply, não tem termo negativo, está no idioma da instância, casou ≥1 termo de **cada** grupo `must_match`, tem ≥`min_intent_hits` termos de intenção e `score ≥ min_score`. Quando dois termos casam no mesmo trecho ("alternativa ao linktree" e "linktree"), só o mais forte pontua.

`defaults.rules` vale para todas as instâncias. As listas `negative_keywords`, `blocked_authors` e `negative_flairs` dos defaults são **somadas** às da instância; as outras chaves são sobrescritas.

### Calibrando com `explain`

```text
$ threadpulse explain -i pt-br --text "Faço live na Twitch e queria um bot pro meu servidor do discord avisar quando entro em live. Alguém sabe como configurar?"

Instância pt-br (pt) · mínimo 6 · peso do título ×1.5

  ✓ grupo 'perfil' (peso 2): meu servidor (+2), em live (+2), twitch (+2)
    intenção: bot ... discord (+3)
    sinais: alguem sabe (+1), ? (+1)
    penalidades: —
    (sinais somam no máximo 3)
    idioma detectado: pt

  Pontuação: 11 (faixa: média)
  Resultado: ✅ VIRARIA ALERTA
```

Esse post foi descartado na primeira versão da config: entre "bot" e "discord" havia 4 palavras e o limite era 3. O `explain` mostrou "intenção insuficiente (0/1)", e a correção foi subir `max_gap_words` para 4 e incluir `bot ... servidor`.

Fluxo recomendado: rode `run --dry-run` por alguns dias, procure falsos positivos e negativos, ajuste termos e pesos, e confira com `explain` antes de commitar.

## O alerta no Discord

Cada alerta é um embed com:

- **título** `[PT-BR] <título do post>`, que é um link para o post;
- **trecho** do texto, em citação, com markdown e links mascarados neutralizados;
- **Origem** (subreddit ou busca do Bluesky), **Publicado** ("há 35 min") e **Relevância** (🔥 alta / ⚡ média / • base);
- **Por que casou** (termos de perfil, intenção, sinais e penalidades com os pontos);
- **Engajamento** (curtidas/respostas ou votos/comentários);
- **Ação**: link para abrir e responder manualmente.

Segurança: `allowed_mentions` vazio (um post com `@everyone` não pinga ninguém), limites de tamanho do Discord respeitados, e a URL do webhook nunca aparece inteira em logs.

## Rodando de graça no GitHub Actions

O workflow `.github/workflows/threadpulse.yml` já está pronto:

1. Suba o repositório no GitHub.
2. Em **Settings → Secrets and variables → Actions → New repository secret**, crie `DISCORD_WEBHOOK_PTBR`, `DISCORD_WEBHOOK_EN`, `BLUESKY_HANDLE` e `BLUESKY_APP_PASSWORD`.
3. Na aba **Actions**, rode **ThreadPulse** manualmente uma vez (marque *dry-run* se quiser só ver o log).
4. Pronto: ele roda a cada 20 minutos.

**Estado (SQLite):** fica no cache do Actions. Cada execução restaura o banco mais recente pelo prefixo `threadpulse-db-` e salva uma chave nova. O passo de salvar usa `if: always()`, então o que já foi notificado fica gravado mesmo se a execução falhar. Se o cache expirar (7 dias sem uso), o pior caso é reenviar alertas das últimas `max_age_hours`. Prefere um banco que nunca expira? Use `examples/github-actions-commit-state.yml`, que guarda o `.db` numa branch `state`.

**Custos e limites:**

- **Repositório público:** minutos gratuitos nos runners padrão. Os segredos continuam protegidos nos Secrets.
- **Repositório privado:** consome a cota mensal do plano (2.000 min no Free). Cada execução conta cerca de 1 minuto, então use `cron: "*/30 * * * *"` (cerca de 1.440 min/mês).
- Em repositório público, o GitHub **desativa agendamentos após 60 dias sem atividade** no repo. Um commit qualquer reativa.
- O horário do `schedule` é aproximado: atrasos de alguns minutos são normais.
- Se a busca anônima do Bluesky der 403 a partir dos IPs do Actions, a senha de app resolve: com ela, a busca passa pelo seu PDS.

## Rodando no seu computador

```bash
threadpulse run --loop --interval 20          # simples: deixa um terminal aberto
```

- **Linux/macOS (cron):** `*/20 * * * * cd /caminho/threadpulse && .venv/bin/threadpulse run --once >> data/cron.log 2>&1`
- **Windows (Agendador de Tarefas):** crie uma tarefa que repete a cada 20 min, com programa `C:\caminho\threadpulse\.venv\Scripts\threadpulse.exe`, argumentos `run --once` e "Iniciar em" `C:\caminho\threadpulse`.

## Robustez

- **HTTP:** timeout em toda chamada, intervalo mínimo por host, leitura de `Retry-After`/`X-RateLimit-*`/`ratelimit-*`, backoff exponencial com jitter, e desistência quando a API pede uma espera longa demais.
- **Falhas isoladas:** uma busca que falha não derruba as outras; um 403 desliga só aquele coletor naquela execução.
- **Entrega garantida:** um post só é marcado como `notified` depois que o Discord confirma (`?wait=true`). Se o envio falhar, ele volta na próxima execução.
- **Sem enxurrada:** no máximo `max_alerts_per_run` por instância; o excedente (os de menor pontuação) fica para a próxima.
- **Banco enxuto:** posts descartados são gravados (para não serem reavaliados), posts velhos não. Retenção configurável.

## Adicionando outra fonte

1. Crie `src/threadpulse/collectors/minha_fonte.py` com uma subclasse de `Collector` (`name`, `SETTINGS_DEFAULTS`, `SOURCE_DEFAULTS`, `validate_settings`, `validate_source`, `collect`).
2. Converta cada item em `Post` (id prefixado: `"minhafonte:<id>"`).
3. Registre a classe em `collectors/__init__.py` (`REGISTRY`).
4. Use em `config.yaml`: `collectors.minha_fonte` e `instances[].sources.minha_fonte`.

Candidatas naturais: Mastodon (timelines de hashtag), Lemmy, Hacker News (Algolia), Stack Exchange.

## Testes

```bash
pytest
```

Os testes não acessam a rede: cobrem o compilador de termos, a pontuação, a config, o SQLite, o retry/rate limit do HTTP, o parsing do Bluesky e do Reddit (RSS e JSON), a montagem dos embeds e o pipeline de ponta a ponta. O CI (`tests.yml`) roda em Python 3.10, 3.12 e 3.13 e executa a demo de replay.

## Roadmap

- [ ] Coletor Mastodon/Lemmy
- [ ] Botões/reações no Discord para marcar "respondido" e alimentar métricas
- [ ] Imagem Docker para self-hosting
- [ ] Relatório semanal (temas mais pedidos, horários de pico)

## Licença

MIT. Veja [LICENSE](LICENSE).
