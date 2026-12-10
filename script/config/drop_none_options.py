#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Remove the ``key = None`` lines that ``odoo-bin --save`` writes.

``--save`` serialises every option, an unset one as the literal string
``None``. Odoo reads that string back as a value, not as an absence: an
option read without a guard against ``"None"`` then acts on it, e.g. the
``install_theme`` and ``uninstall`` options of the Odoo 13 and 14 forks ask
for a theme or a module named ``None`` at every start with ``-d``.

An absent key falls back to the option's default, which is what ``None``
meant when it was saved; removing the line therefore keeps the
configuration and drops the false value. Only the ``[options]`` section is
touched, the other lines are kept byte for byte.
"""

import argparse
import re
import sys

NONE_OPTION = re.compile(r"^\s*[A-Za-z0-9_.-]+\s*=\s*None\s*$")
SECTION = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")


def drop_none_options(text):
    """Return ``(text, keys)``: the text without the ``[options]`` lines
    whose value is ``None``, and the keys of the removed lines."""
    kept = []
    dropped = []
    section = None
    for line in text.splitlines(keepends=True):
        match = SECTION.match(line)
        if match:
            section = match.group("name").strip()
        elif section == "options" and NONE_OPTION.match(line):
            dropped.append(line.split("=", 1)[0].strip())
            continue
        kept.append(line)
    return "".join(kept), dropped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "config", nargs="?", default="config.conf", help="Odoo configuration file"
    )
    args = parser.parse_args(argv)
    try:
        with open(args.config) as f:
            text = f.read()
    except FileNotFoundError:
        return 0
    new_text, dropped = drop_none_options(text)
    if dropped:
        with open(args.config, "w") as f:
            f.write(new_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
