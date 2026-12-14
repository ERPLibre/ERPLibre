#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile tient-il, de la base à la connexion ?

Le cycle de vie complet de l'Odoo du banc, sur de VRAIES bases
PostgreSQL et un vrai Odoo 18, sans téléphone ni adb : exporte le module
de chat, construit le gabarit `mobile_bench_tpl` s'il manque ou est
périmé, en copie `mobile_bench`, démarre Odoo, s'y connecte par
JSON-RPC en `bench_peer`, remet la base à zéro, s'y connecte de nouveau,
puis supprime les deux bases.

Il vit dans `long_test/` : la construction du gabarit dure des minutes,
et il faut un checkout qui porte `odoo18.0/`, ce qu'un worktree git
n'a pas. `--root` le nomme ; le code exécuté reste celui du checkout qui
porte ce script.

Il refuse de partir quand `mobile_bench` existe déjà ou que l'Odoo du
banc tourne : ce sont les données de quelqu'un. Les deux bases qu'il
crée disparaissent à la fin, même après un échec ; les secrets restent
dans `private/mobile_bench/bench.env` de la racine, créés s'ils
manquent.

```
.venv.erplibre/bin/python long_test/mobile_bench_smoke.py --root <checkout>
```

Code de sortie : 0 quand tout passe, 1 sur un échec, 2 sur un refus.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402

LOGIN = "bench_peer"


def dire(texte):
    print(texte, flush=True)


def secrets_du_banc(p):
    """Les secrets de `p.env`, complétés par ceux qui manquent. BenchError
    quand le fichier est abîmé : il n'est jamais réécrit par-dessus."""
    valeurs, probleme = mb.load_env(p.env)
    if probleme:
        raise mb.BenchError(f"{probleme}; fix or remove it first")
    neufs = {k: v for k, v in mb.new_secrets().items() if not valeurs.get(k)}
    if neufs:
        mb.write_env(p, p.env, neufs)
        valeurs.update(neufs)
    return valeurs


def connexion(base, password, opener=srv._direct_open):
    """L'uid de LOGIN sur `mobile_bench`, par /web/session/authenticate.
    BenchError quand Odoo refuse ou ne rend pas d'uid."""
    resultat = srv.jsonrpc(
        base,
        "/web/session/authenticate",
        {"db": mb.DB, "login": LOGIN, "password": password},
        timeout=30.0,
        opener=opener,
    )
    uid = resultat.get("uid") if isinstance(resultat, dict) else None
    if not isinstance(uid, int) or uid <= 0:
        raise mb.BenchError(f"login {LOGIN} refused: {resultat!r}")
    return uid


class Chrono:
    """Durées nommées, affichées au fil de l'eau."""

    def __init__(self):
        self.durees = []

    def mesurer(self, nom, fonction, *args, **kw):
        debut = time.monotonic()
        resultat = fonction(*args, **kw)
        duree = time.monotonic() - debut
        self.durees.append((nom, duree))
        dire(f"  {nom}: {duree:.1f} s")
        return resultat


def tout_supprimer(p, run):
    """Arrête l'Odoo du banc et supprime les deux bases ; rend les erreurs
    rencontrées, sans s'arrêter à la première."""
    erreurs = []
    for etape, fonction in (
        ("stop odoo", lambda: srv.stop_odoo(p)),
        (f"drop {mb.DB}", lambda: srv.drop(p, mb.DB, run=run)),
        (f"drop {mb.TEMPLATE}", lambda: srv.drop(p, mb.TEMPLATE, run=run)),
    ):
        try:
            fonction()
        except (mb.BenchError, OSError) as e:
            erreurs.append(f"{etape}: {e}")
    return erreurs


def cycle(p, python, run, chrono):
    """create → start → login → reset → start → login, sur une racine
    dont l'Odoo est arrêté et qui n'a pas de `mobile_bench`."""
    secrets = secrets_du_banc(p)
    state, probleme = mb.load_state(p.state)
    if probleme:
        dire(f"  {probleme}; default ports used")
    ports = state["ports"]
    base = f"http://127.0.0.1:{ports['odoo']}"

    source = chrono.mesurer(
        "export module", srv.export_module, p, p.root / mb.ADDONS_REPO, run=run
    )
    dire(f"  {mb.CHAT_MODULE} {source.sha[:7]} {source.version}")
    cle = mb.template_key(source.sha, srv.odoo_sha(p, run=run), srv.POST_INSTALL)
    srv.write_odoo_conf(p, secrets, ports)
    etat = srv.template_state(p, cle, run=run)
    dire(f"  template {etat}")
    if etat != "ok":
        # Sans adresse LAN connue, la rangée STUN vise la boucle locale,
        # comme Bench._build ; le démarrage du banc la réécrit (set_stun).
        uri = mb.stun_uri(state.get("lan_ip") or "127.0.0.1", ports)
        chrono.mesurer(
            "template build",
            srv.build_template,
            p,
            python,
            secrets,
            base,
            cle,
            stun_uri=uri,
            run=run,
            log=lambda ligne: dire(f"  {ligne}"),
        )
    chrono.mesurer("copy", srv.copy_template, p, run=run)

    for tour in ("create", "reset"):
        chrono.mesurer(f"start ({tour})", srv.start_odoo, p, python, secrets, ports)
        uid = chrono.mesurer(
            f"login ({tour})", connexion, base, secrets["BENCH_PEER_PASSWORD"]
        )
        dire(f"login {LOGIN} ok (uid {uid}, after {tour})")
        if tour == "create":
            debut = time.monotonic()
            srv.stop_odoo(p)
            srv.drop(p, mb.DB, run=run)
            srv.copy_template(p, run=run)
            chrono.durees.append(("reset", time.monotonic() - debut))
            dire(f"  reset: {chrono.durees[-1][1]:.1f} s")


def main(argv=None, run=subprocess.run):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=RACINE,
        help="ERPLibre checkout that holds odoo18.0/ (default: this checkout)",
    )
    args = parser.parse_args(argv)
    p = mb.paths(args.root.resolve())
    try:
        python = mb.odoo_venv_python(p.root)
        if srv.db_exists(mb.DB, run=run):
            raise mb.BenchError(f"{mb.DB} already exists; drop it from the bench first")
        # L'Odoo du banc qui tourne tient ce port, comme tout autre serveur.
        port = mb.load_state(p.state)[0]["ports"]["odoo"]
        proprietaire = srv.port_owner(port, run=run)
        if proprietaire:
            raise mb.BenchError(f"port {port} is held by {proprietaire}; stop it first")
    except mb.BenchError as e:
        dire(f"refused: {e}")
        return 2

    chrono = Chrono()
    code = 0
    try:
        cycle(p, python, run, chrono)
    except (mb.BenchError, OSError) as e:
        dire(f"FAILED: {e}")
        code = 1
    finally:
        debut = time.monotonic()
        erreurs = tout_supprimer(p, run)
        dire(f"  drop all: {time.monotonic() - debut:.1f} s")
    restantes = [n for n in (mb.DB, mb.TEMPLATE) if srv.db_exists(n, run=run)]
    for erreur in erreurs:
        dire(f"FAILED: {erreur}")
    if restantes:
        dire(f"FAILED: still present: {', '.join(restantes)}")
    if erreurs or restantes:
        code = 1
    dire("ok" if code == 0 else "failed")
    return code


if __name__ == "__main__":
    sys.exit(main())
