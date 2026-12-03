"""Interface de linha de comando.

Exemplos::

    threadpulse check-config
    threadpulse run --dry-run                       # coleta real, imprime no terminal
    threadpulse run --dry-run --replay examples/sample_posts.json   # sem rede nem credenciais
    threadpulse run --once                          # modo cron / GitHub Actions
    threadpulse run --loop --interval 20            # daemon local, a cada 20 min
    threadpulse explain -i pt-br --text "sou streamer e queria uma alternativa ao linktree, alguém indica?"
    threadpulse test-webhook -i en
    threadpulse stats
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .collectors import BlueskyCollector, ReplayCollector, build_collectors
from .config import AppConfig, ConfigError, InstanceConfig, load_config
from .http import HttpClient
from .i18n import labels
from .matching import RuleEngine
from .models import Post
from .notifiers import ConsoleNotifier, DiscordWebhookNotifier, NotifierDisabled, is_valid_webhook
from .pipeline import Pipeline, RunStats
from .storage import Store

log = logging.getLogger("threadpulse")

EXIT_OK, EXIT_CONFIG, EXIT_COLLECTION_FAILED = 0, 1, 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="threadpulse",
        description="Radar de intenção: encontra pedidos de ajuda e avisa no Discord. Só escuta — nunca posta.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-c", "--config", default=os.getenv("THREADPULSE_CONFIG", "config.yaml"), help="caminho do config.yaml"
    )
    parser.add_argument("--env-file", default=".env", help="arquivo .env com os segredos (padrão: .env)")
    parser.add_argument(
        "--log-level", default=os.getenv("LOG_LEVEL", "INFO"), choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    sub = parser.add_subparsers(dest="command", metavar="<comando>")

    run = sub.add_parser("run", help="executa a coleta (uma vez por padrão)")
    run.add_argument("--once", action="store_true", help="uma única execução (padrão; útil para deixar explícito no cron)")
    run.add_argument("--loop", action="store_true", help="repete a cada --interval minutos até Ctrl+C")
    run.add_argument("--interval", type=float, default=20, help="minutos entre execuções no --loop (padrão: 20)")
    run.add_argument("--dry-run", action="store_true", help="não envia ao Discord nem grava no banco; imprime no terminal")
    run.add_argument("-i", "--instance", action="append", help="roda só esta instância (pode repetir)")
    run.add_argument("--ignore-seen", action="store_true", help="reavalia posts já processados (calibração)")
    run.add_argument("--max-alerts", type=int, help="limite de alertas por instância nesta execução")
    run.add_argument("--replay", metavar="ARQUIVO", help="usa posts de um JSON local em vez das redes")

    explain = sub.add_parser("explain", help="mostra como as regras pontuam um texto (offline)")
    explain.add_argument("-i", "--instance", required=True)
    explain.add_argument("--text", help="texto do post (sem título, como no Bluesky)")
    explain.add_argument("--title", default="")
    explain.add_argument("--body", default="")
    explain.add_argument("--file", help="lê o corpo de um arquivo de texto")
    explain.add_argument("--age-minutes", type=float, default=10)

    sub.add_parser("check-config", help="valida config, segredos e coletores")
    test = sub.add_parser("test-webhook", help="envia um embed de teste para o canal da instância")
    test.add_argument("-i", "--instance", required=True)
    sub.add_parser("stats", help="resumo do banco SQLite")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.log_level)
    _load_env(args.env_file)
    if not args.command:
        parser.print_help()
        return EXIT_OK
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        log.error("Configuração inválida: %s", exc)
        return EXIT_CONFIG
    for warning in config.warnings:
        log.warning("config: %s", warning)

    handlers = {
        "run": cmd_run,
        "explain": cmd_explain,
        "check-config": cmd_check_config,
        "test-webhook": cmd_test_webhook,
        "stats": cmd_stats,
    }
    try:
        return handlers[args.command](config, args)
    except ConfigError as exc:
        log.error("%s", exc)
        return EXIT_CONFIG
    except KeyboardInterrupt:
        log.info("Interrompido.")
        return EXIT_OK


# -- run ---------------------------------------------------------------------
def cmd_run(config: AppConfig, args: argparse.Namespace) -> int:
    only = set(args.instance or [])
    for inst_id in only:
        config.instance(inst_id)  # valida

    http = HttpClient(config.http)
    if args.replay:
        collectors = {"replay": ReplayCollector(args.replay)}
        log.info("Modo replay: lendo posts de %s", args.replay)
    else:
        collectors = build_collectors(config, http)
        if not collectors:
            log.error("Nenhum coletor ativo em collectors:. Ative ao menos um (ex.: bluesky.enabled: true).")
            return EXIT_CONFIG

    if not args.dry_run:
        missing = [
            i.webhook_env for i in config.instances
            if i.enabled and (not only or i.id in only) and not i.webhook_url
        ]
        if missing:
            log.error("Variáveis de webhook ausentes: %s (use --dry-run para testar sem Discord)", ", ".join(missing))
            return EXIT_CONFIG

    console = ConsoleNotifier(snippet_chars=config.discord.snippet_chars)

    def notifier_factory(instance: InstanceConfig):  # noqa: ANN202
        if args.dry_run:
            return console
        return DiscordWebhookNotifier(instance.webhook_url or "", instance, config.discord, http)

    stop = threading.Event()
    _install_signal_handlers(stop)
    exit_code = EXIT_OK
    with Store(config.storage.path, readonly=args.dry_run) as store:
        pipeline = Pipeline(
            config, collectors, store, notifier_factory,
            dry_run=args.dry_run, ignore_seen=args.ignore_seen, max_alerts=args.max_alerts,
        )
        while True:
            stats = pipeline.run(only or None)
            _report(stats)
            exit_code = EXIT_COLLECTION_FAILED if stats.collection_failed else EXIT_OK
            if not args.loop or stop.is_set():
                break
            log.info("Próxima execução em %.0f min (Ctrl+C para sair)", args.interval)
            if stop.wait(args.interval * 60):
                break
    return exit_code


def _report(stats: RunStats) -> None:
    t = stats.totals
    mode = " (dry-run)" if stats.dry_run else ""
    log.info(
        "Resumo%s: coletados=%d novos=%d relevantes=%d enviados=%d adiados=%d falhas=%d erros=%d",
        mode, t["fetched"], t["new"], t["matched"], t["sent"], t["deferred"], t["failed"], t["errors"],
    )
    for inst_id, st in stats.instances.items():
        for error in st.errors:
            log.warning("[%s] %s", inst_id, error)

    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        rows = [
            f"| {i} | {s.fetched} | {s.new} | {s.matched} | {s.sent} | {s.deferred} | {len(s.errors)} |"
            for i, s in stats.instances.items()
        ]
        text = "\n".join(
            [
                f"### ThreadPulse{mode} — {stats.started_at}",
                "| instância | coletados | novos | relevantes | enviados | adiados | erros |",
                "|---|---|---|---|---|---|---|",
                *rows,
                "",
            ]
        )
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def _install_signal_handlers(stop: threading.Event) -> None:
    def handler(signum, frame):  # noqa: ANN001, ARG001
        log.info("Sinal recebido; encerrando após a etapa atual.")
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):  # fora da thread principal / Windows sem SIGTERM
            pass


# -- explain -------------------------------------------------------------------
def cmd_explain(config: AppConfig, args: argparse.Namespace) -> int:
    instance = config.instance(args.instance)
    body = args.body
    if args.file:
        body = Path(args.file).read_text(encoding="utf-8")
    if args.text:
        body = args.text
    if not (args.title or body):
        log.error("Informe --text, ou --title/--body, ou --file")
        return EXIT_CONFIG

    now = datetime.now(timezone.utc)
    post = Post(
        id="explain", source="explain", origin="explain", title=args.title, body=body,
        url="https://example.com", created_at=now - timedelta(minutes=args.age_minutes),
    )
    result = RuleEngine(instance.rules, instance.language).evaluate(post, now)
    rules = instance.rules

    print(f"\nInstância {instance.id} ({instance.language}) · mínimo {rules.min_score:g} · peso do título ×{rules.title_weight:g}\n")
    for group in rules.must_match:
        hits = result.groups.get(group.name, [])
        mark = "✓" if hits else "✗"
        detail = ", ".join(f"{h.term} (+{h.points:g}{' título' if h.in_title else ''})" for h in hits) or "nenhum termo"
        print(f"  {mark} grupo '{group.name}' (peso {group.weight:g}): {detail}")
    for label, hits, sign in (("intenção", result.intent, "+"), ("sinais", result.signals, "+"), ("penalidades", result.penalties, "−")):
        detail = ", ".join(f"{h.term} ({sign}{h.points:g}{' título' if h.in_title else ''})" for h in hits) or "—"
        print(f"    {label}: {detail}")
    if result.signals:
        print(f"    (sinais somam no máximo {rules.signal_cap:g})")
    if result.negatives:
        print(f"    negativas: {', '.join(result.negatives)}")
    if result.language:
        print(f"    idioma detectado: {result.language}")
    print(f"\n  Pontuação: {result.score:g} (faixa: {labels(instance.locale)[result.tier]})")
    if result.accepted:
        print("  Resultado: ✅ VIRARIA ALERTA\n")
    else:
        print("  Resultado: ❌ descartado")
        for reason in result.rejections:
            print(f"    - {reason}")
        print()
    return EXIT_OK


# -- check-config ------------------------------------------------------------
def cmd_check_config(config: AppConfig, args: argparse.Namespace) -> int:  # noqa: ARG001
    ok = True
    print(f"\nConfig: {config.path}  ·  banco: {config.storage.path}  (retenção {config.storage.retention_days} dias)")
    print("\nColetores:")
    for name, settings in config.collectors.items():
        state = "ativo" if settings.get("enabled") else "desativado"
        extra = ""
        if name == "bluesky" and settings.get("enabled"):
            probe = BlueskyCollector(HttpClient(config.http), settings)
            extra = " · login com senha de app" if probe.uses_auth else " · busca anônima (pode dar 403; recomendado usar senha de app)"
            if settings["auth"] == "app_password" and not probe.uses_auth:
                extra = " · ✗ auth=app_password, mas faltam BLUESKY_HANDLE/BLUESKY_APP_PASSWORD"
                ok = False
        if name == "reddit" and settings.get("enabled"):
            extra = " · ⚠ o Reddit fechou RSS/JSON sem login em 2026; espere 403/404"
        print(f"  - {name}: {state}{extra}")

    print("\nInstâncias:")
    for inst in config.instances:
        webhook = inst.webhook_url
        if not webhook:
            hook = f"✗ {inst.webhook_env} não definido"
        elif not is_valid_webhook(webhook):
            hook = f"✗ {inst.webhook_env} não parece um webhook do Discord"
            ok = False
        else:
            hook = f"✓ {inst.webhook_env}"
        r = inst.rules
        print(f"  [{inst.id}] {inst.label} · idioma {inst.language} · {'ativa' if inst.enabled else 'desativada'} · {hook}")
        for name, src in inst.sources.items():
            if name == "bluesky":
                print(f"      bluesky: {len(src['queries'])} buscas, lang={src.get('lang') or inst.language}")
            elif name == "reddit":
                print(f"      reddit: {len(src['subreddits'])} subreddits, {len(src['searches'])} buscas")
        groups = ", ".join(f"{g.name}({len(g.terms)})" for g in r.must_match) or "nenhum"
        print(
            f"      regras: must_match={groups} intenção={len(r.intent)} sinais={len(r.signals)} "
            f"penalidades={len(r.penalties)} negativas={len(r.negatives)} · mínimo {r.min_score:g} · até {r.max_age_hours:g} h"
        )
    if config.warnings:
        print("\nAvisos:")
        for w in config.warnings:
            print(f"  ⚠ {w}")
    print("\n" + ("Tudo certo." if ok else "Há problemas acima.") + "\n")
    return EXIT_OK if ok else EXIT_CONFIG


# -- test-webhook / stats --------------------------------------------------------
def cmd_test_webhook(config: AppConfig, args: argparse.Namespace) -> int:
    instance = config.instance(args.instance)
    if not instance.webhook_url:
        log.error("%s não está definido (.env ou secrets)", instance.webhook_env)
        return EXIT_CONFIG
    try:
        notifier = DiscordWebhookNotifier(instance.webhook_url, instance, config.discord, HttpClient(config.http))
        ok = notifier.send_test()
    except NotifierDisabled as exc:
        log.error("%s", exc)
        return EXIT_CONFIG
    log.info("Teste enviado para [%s]." if ok else "Falha ao enviar o teste para [%s].", instance.id)
    return EXIT_OK if ok else EXIT_COLLECTION_FAILED


def cmd_stats(config: AppConfig, args: argparse.Namespace) -> int:  # noqa: ARG001
    if not config.storage.path.exists():
        print("Banco ainda não existe — rode `threadpulse run` primeiro.")
        return EXIT_OK
    with Store(config.storage.path, readonly=True) as store:
        data = store.stats()
    print("\nPosts processados:")
    for row in data["per_instance"]:
        print(f"  [{row['instance_id']}] {row['source']:<8} {row['status']:<9} {row['total']}")
    print("\nÚltimos alertas:")
    for row in data["recent_alerts"]:
        print(f"  {row['processed_at']}  [{row['instance_id']}] {row['score']:>5}  {row['title'][:70]}")
    print("\nÚltimas execuções:")
    for row in data["runs"]:
        flag = " (dry)" if row["dry_run"] else ""
        print(
            f"  {row['finished_at']}{flag}  coletados={row['fetched']} novos={row['new']} "
            f"relevantes={row['matched']} enviados={row['sent']} erros={row['errors']}"
        )
    print()
    return EXIT_OK


# -- infra ---------------------------------------------------------------------
def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _load_env(env_file: str) -> None:
    path = Path(env_file)
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv é opcional
        log.warning("python-dotenv não instalado; %s ignorado", env_file)
        return
    load_dotenv(path, override=False)  # variáveis já definidas (ex.: secrets do Actions) têm prioridade
