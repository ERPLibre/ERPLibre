#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Relever les empreintes des images épinglées d'un fichier compose.

    python3 script/docker/compose_digest.py [--apply] [FICHIER ...]
    python3 script/docker/compose_digest.py --tag frappe/erpnext=v16.65.0 \\
        docker/docker-compose_erpnext_16.yml --apply

Seules les lignes « image: dépôt:étiquette@sha256:… » sont relues : une
image sans empreinte, comme celles des compose d'Odoo, n'est pas touchée,
et le reste du fichier, commentaires compris, est rendu octet pour octet.
L'empreinte est celle de l'étiquette au Docker Hub, l'index
multi-architecture quand l'image en publie un. --tag DÉPÔT=ÉTIQUETTE change
aussi l'étiquette des images de ce dépôt ; une étiquette que le Hub ne
connaît pas encore garde l'image telle quelle, et c'est dit, sans changer
le code de sortie. Une image dont
le Hub ne rend pas l'empreinte de sa propre étiquette, Hub injoignable
compris, fait tout refuser : rien n'est écrit. Sans fichier,
docker/docker-compose_*.yml.

Sans --apply rien n'est écrit. Codes de sortie : 0 rien à faire ou écrit,
1 refus, 2 fichier ou Docker Hub illisible, 3 (PENDING) des changements
montrés et non écrits.
"""

import argparse
import glob
import os
import re
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common.pin import Network, image_ref, split_image  # noqa

ROOT = new_path
DEFAULT_GLOB = os.path.join("docker", "docker-compose_*.yml")

# Code de sortie d'un essai à blanc qui a trouvé quoi changer.
PENDING = 3

# « image: » suivi d'une référence épinglée seule sur sa ligne ; la valeur
# peut être entre guillemets.
_IMAGE_LINE = re.compile(
    r"^(?P<head>[ \t]*image:[ \t]*)(?P<q>[\"']?)"
    r"(?P<ref>[^\s\"'@]+:[^\s\"'@]+@sha256:[0-9a-f]{64})"
    r"(?P=q)[ \t]*$",
    re.M,
)


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def hub_repo(repo):
    """Le nom du dépôt `repo` au Docker Hub : sans « docker.io/ », et sous
    « library/ » pour une image officielle nommée sans espace de noms."""
    repo = repo.removeprefix("docker.io/")
    return repo if "/" in repo else f"library/{repo}"


def pinned_refs(text):
    """Les références épinglées de `text`, chacune une fois, dans l'ordre."""
    seen = []
    for m in _IMAGE_LINE.finditer(text):
        if m.group("ref") not in seen:
            seen.append(m.group("ref"))
    return seen


def refreshed(net, refs, tags):
    """({ancienne: nouvelle}, [(dépôt:étiquette, gardée)],
    [dépôt:étiquette illisible]) pour `refs`.

    `tags` mappe un dépôt au sens de hub_repo vers l'étiquette voulue ; un
    dépôt absent garde la sienne. Une étiquette demandée par `tags` dont le
    Hub ne rend pas d'empreinte garde la référence entière, listée en
    second. Sans empreinte pour l'étiquette que la référence porte déjà,
    publiée quand elle a été épinglée, le Hub n'a pas répondu : la référence
    est gardée et listée en troisième.
    """
    new, kept, failed = {}, [], []
    for ref in refs:
        repo, tag, _digest = split_image(ref)
        want = tags.get(hub_repo(repo), tag)
        digest = net.hub_digest(hub_repo(repo), want)
        if digest:
            new[ref] = image_ref(repo, want, digest)
        else:
            new[ref] = ref
            if want == tag:
                failed.append(f"{repo}:{tag}")
            else:
                kept.append((f"{repo}:{want}", ref))
    return new, kept, failed


def rewrite(text, mapping):
    """`text` où chaque ligne d'image épinglée prend sa nouvelle référence
    de `mapping` ; guillemets, indentation et autres lignes gardés."""

    def one(m):
        ref = mapping.get(m.group("ref"), m.group("ref"))
        tail = m.group(0)[m.end("ref") - m.start(0) :]
        return m.group("head") + m.group("q") + ref + tail

    return _IMAGE_LINE.sub(one, text)


# La grammaire d'une étiquette Docker : l'étiquette va telle quelle dans le
# chemin de l'URL du Hub, où « / », « ? » ou « .. » désigneraient une autre
# ressource que l'étiquette demandée.
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def parse_tags(values):
    """{dépôt: étiquette} des --tag DÉPÔT=ÉTIQUETTE ; ValueError pour une
    valeur sans « = », sans dépôt, ou dont l'étiquette sort de _TAG."""
    tags = {}
    for value in values or ():
        repo, sep, tag = value.partition("=")
        if not sep or not repo or not _TAG.fullmatch(tag):
            raise ValueError(value)
        tags[hub_repo(repo)] = tag
    return tags


def read_texts(files):
    """{chemin: texte} des `files`, ou None après l'avoir dit quand l'un
    d'eux ne se lit pas. Le texte est lu sans traduire les fins de ligne."""
    texts = {}
    for path in files:
        try:
            with open(path, encoding="utf-8", newline="") as f:
                texts[path] = f.read()
        except OSError as e:
            print(t("Cannot read %s: %s") % (path, e))
            return None
    return texts


def unknown_tag_repo(tags, texts):
    """Le premier dépôt de `tags` sans image épinglée dans `texts`, après
    l'avoir dit ; None quand tous y figurent."""
    known = {
        hub_repo(split_image(ref)[0])
        for text in texts.values()
        for ref in pinned_refs(text)
    }
    for repo in tags:
        if repo not in known:
            print(t("No pinned image of %s in these files.") % repo)
            return repo
    return None


def plan_file(net, path, text, tags):
    """(nouveau texte ou None, [dépôt:étiquette illisible]) pour `path`.

    Affiche ce qui est gardé, illisible ou changé. None quand le texte ne
    change pas : sans image épinglée, ou empreintes déjà à jour."""
    refs = pinned_refs(text)
    if not refs:
        print(t("No pinned image in %s: left alone.") % os.path.relpath(path))
        return None, []
    mapping, kept, failed = refreshed(net, refs, tags)
    for name, ref in kept:
        print(t("No %s image on Docker Hub yet: keeping %s.") % (name, ref))
    for name in failed:
        print(t("Cannot read the digest of %s on Docker Hub.") % name)
    new_text = rewrite(text, mapping)
    if new_text == text:
        if not failed:
            print(t("Digests up to date in %s.") % os.path.relpath(path))
        return None, failed
    print(os.path.relpath(path))
    for old, new in mapping.items():
        if new != old:
            print("  " + t("Image %s -> %s") % (old, new))
    return new_text, failed


def main(argv=None, net=None, root=ROOT):
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("files", nargs="*", help="Compose files")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--tag",
        action="append",
        metavar="REPO=TAG",
        help="Move the images of REPO to TAG",
    )
    args = parser.parse_args(argv)
    try:
        tags = parse_tags(args.tag)
    except ValueError as e:
        print(t("--tag expects REPO=TAG, not %s.") % e)
        return 1
    files = args.files or sorted(glob.glob(os.path.join(root, DEFAULT_GLOB)))
    net = net or Network(None)

    texts = read_texts(files)
    if texts is None:
        return 2
    if unknown_tag_repo(tags, texts):
        return 1
    pending, unread = {}, []
    for path, text in texts.items():
        new_text, failed = plan_file(net, path, text, tags)
        unread += failed
        if new_text is not None:
            pending[path] = new_text
    if unread:
        print(t("Docker Hub unreadable: nothing written."))
        return 2
    if not pending:
        return 0
    if not args.apply:
        print(t("Nothing written: add --apply."))
        return PENDING
    for path, new_text in pending.items():
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        print(t("Written %s.") % os.path.relpath(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
