#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Convertit la sortie « json1 » de ShellCheck en SARIF 2.1.0.

GitHub code scanning (onglet Security) ne lit que le SARIF, et ShellCheck
n'en écrit pas. Le flux de travail .github/workflows/shellcheck.yml passe
par ce script entre les deux :

    shellcheck -f json1 -S warning <fichiers> > shellcheck.json
    script/analyse/shellcheck_sarif.py shellcheck.json \\
        --shellcheck "$(command -v shellcheck)" -o shellcheck.sarif

L'entrée se lit dans le fichier nommé, ou sur stdin sans argument ou avec
« - » ; la sortie va dans -o, ou sur stdout. Une entrée vide, ou une liste
« comments » vide, donne un SARIF valide sans aucun résultat.

Correspondance :

- un seul « run », dont l'outil s'appelle « ShellCheck » ; sa version vient
  de --tool-version, ou de « <binaire> --version » avec --shellcheck, et
  reste absente sans l'un ni l'autre ;
- une règle par code « SC<code> », dans l'ordre de première apparition ; sa
  description courte est générique, « ShellCheck SC<code> », et son aide la
  page du wiki de ShellCheck. Le message de ShellCheck nomme souvent la
  variable ou la commande en cause : il ne décrit qu'une occurrence, et
  reste donc dans le message de chaque résultat ;
- un résultat par commentaire : « error » reste « error », « warning » reste
  « warning », « info » et « style » deviennent « note » ;
- l'emplacement est relatif à --root (le dossier courant par défaut), en
  séparateurs POSIX et sans « ./ » de tête : GitHub résout ces chemins
  depuis la racine du dépôt extrait. Les colonnes de json1 comptent une
  tabulation pour un caractère, partent de 1 et finissent APRÈS le dernier
  caractère, ce que SARIF attend aussi : elles passent telles quelles.

Aucune empreinte (partialFingerprints) n'est écrite : l'action
upload-sarif de GitHub calcule la sienne à partir du fichier extrait.
"""

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
INFORMATION_URI = "https://www.shellcheck.net"
WIKI_URI = "https://www.shellcheck.net/wiki/"

# ShellCheck a quatre sévérités, SARIF trois niveaux de résultat.
LEVELS = {
    "error": "error",
    "warning": "warning",
    "info": "note",
    "style": "note",
}


def normalize_path(path, root=None):
    """Rend `path` relatif à `root`, en séparateurs POSIX et sans « ./ ».

    Un chemin absolu sous `root` devient relatif ; un chemin absolu hors de
    `root` reste absolu, faute de mieux. `root` vaut le dossier courant
    quand il est absent."""
    if os.path.isabs(path):
        base = os.path.abspath(root or os.getcwd())
        relative = os.path.relpath(path, base)
        if relative != os.pardir and not relative.startswith(os.pardir + os.sep):
            path = relative
    return posixpath.normpath(path.replace(os.sep, "/"))


def _region(comment):
    """La région SARIF d'un commentaire json1. Une fin incohérente (avant le
    début) est omise : la région se réduit alors à son point de départ."""
    start_line = int(comment["line"])
    start_column = int(comment.get("column") or 1)
    region = {"startLine": start_line, "startColumn": start_column}
    end_line = comment.get("endLine")
    end_column = comment.get("endColumn")
    if end_line is None or end_column is None:
        return region
    end_line = int(end_line)
    end_column = int(end_column)
    if end_line < start_line or (end_line == start_line and end_column < start_column):
        return region
    region["endLine"] = end_line
    region["endColumn"] = end_column
    return region


def convert(data, tool_version=None, root=None):
    """Construit le document SARIF (un dict) depuis `data`, la sortie json1
    déjà décodée : un dict qui porte « comments », ou None pour une entrée
    vide."""
    comments = (data or {}).get("comments") or []
    rules = []
    rule_index = {}
    results = []
    for comment in comments:
        rule_id = f"SC{int(comment['code'])}"
        if rule_id not in rule_index:
            rule_index[rule_id] = len(rules)
            rules.append(
                {
                    "id": rule_id,
                    "name": rule_id,
                    "shortDescription": {"text": f"ShellCheck {rule_id}"},
                    "helpUri": WIKI_URI + rule_id,
                }
            )
        results.append(
            {
                "ruleId": rule_id,
                "ruleIndex": rule_index[rule_id],
                "level": LEVELS.get(comment.get("level"), "note"),
                "message": {"text": comment["message"]},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {
                                "uri": normalize_path(comment["file"], root)
                            },
                            "region": _region(comment),
                        }
                    }
                ],
            }
        )
    driver = {
        "name": "ShellCheck",
        "informationUri": INFORMATION_URI,
        "rules": rules,
    }
    if tool_version:
        driver["version"] = tool_version
    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }


def parse_json1(text):
    """Décode la sortie json1 ; une entrée vide ou blanche rend None."""
    if not text.strip():
        return None
    return json.loads(text)


def shellcheck_version(binary):
    """La version que « <binary> --version » annonce, ou None si la sortie
    ne porte pas de ligne « version: »."""
    output = subprocess.run(
        [binary, "--version"], capture_output=True, text=True, check=True
    ).stdout
    match = re.search(r"^version:\s*(\S+)", output, re.MULTILINE)
    return match.group(1) if match else None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert ShellCheck json1 output to SARIF 2.1.0."
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        help="json1 file to read; stdin when absent or '-'",
    )
    parser.add_argument(
        "-o", "--output", help="SARIF file to write; stdout when absent"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--tool-version", help="ShellCheck version to report")
    group.add_argument(
        "--shellcheck",
        metavar="BINARY",
        help="ShellCheck binary whose --version is reported",
    )
    parser.add_argument(
        "--root",
        help="directory paths are made relative to; the current one by default",
    )
    args = parser.parse_args(argv)

    if args.input == "-":
        text = sys.stdin.read()
    else:
        with open(args.input, encoding="utf-8") as stream:
            text = stream.read()
    version = args.tool_version
    if args.shellcheck:
        version = shellcheck_version(args.shellcheck)

    sarif = convert(parse_json1(text), tool_version=version, root=args.root)
    rendered = json.dumps(sarif, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            stream.write(rendered)
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
