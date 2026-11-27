#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import contextlib
import shlex
import subprocess
import sys
import uuid

from code_writer import CodeWriter

# import tokenize


def get_config():
    """Parse command line arguments, extracting the config file name,
    returning the union of config file and command line arguments

    :return: dict of config file settings and command line arguments
    """
    # TODO update description
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
        Transform a python file in code writer format python file.
""",
        epilog="""\
""",
    )
    parser.add_argument(
        "-f",
        "--file",
        dest="file",
        required=True,
        help="Path of file to transform to code_writer.",
    )
    parser.add_argument(
        "-o", "--output", dest="output", help="The output file."
    )
    args = parser.parse_args()
    return args


def count_space_tab(word, group_space=4):
    """

    :param word:
    :param group_space: count tab for number of group_space
    :return: number of tab, or -1 if ignore line or empty, nb_space of over
    """
    nb_tab = 0
    nb_space = 0
    for s_char in word:
        if s_char in ["\n", "\r"]:
            return -1, 0
        elif s_char in ["\t"]:
            nb_tab += 1
        elif s_char == " ":
            nb_space += 1
            if nb_space == group_space:
                nb_space = 0
                nb_tab += 1
        else:
            # Finish to count
            break
    return nb_tab, nb_space


def main():
    config = get_config()
    cw = CodeWriter()
    last_nb_tab = 0
    nb_tab = 0
    no_tab = 0
    block_spaces = {}

    # Validate file format, with the interpreter running this script; the
    # quoted path reaches tabnanny as one argument, spaces included
    out = subprocess.run(
        f"{shlex.quote(sys.executable)} -m tabnanny"
        f" {shlex.quote(config.file)}",
        shell=True,
        capture_output=True,
        text=True,
    )
    result = (out.stdout or "") + (out.stderr or "")
    if result:
        print(result)
        sys.exit(1)

    # with tokenize.open(config.file) as f:
    #     tokens = tokenize.generate_tokens(f.readline)
    #     for token in tokens:
    #         print(token)

    cw.emit("from code_writer import CodeWriter")
    cw.emit("cw = CodeWriter()")
    unique_str = f"#{uuid.uuid4().hex}#"

    no_line = 1
    line = ""
    with open(config.file, "r") as file:
        for line in file.readlines():
            nb_tab, nb_space = count_space_tab(line)
            diff_tab = nb_tab - last_nb_tab
            new_line = line.strip()

            # Support \, because with cw.emit("\") this will break
            new_line = new_line.replace("\\", "\\\\")
            # Support " into string
            new_line = new_line.replace('"', '\\"')
            # Fix """
            new_line = new_line.replace('\\"\\"\\"', unique_str)

            status_no_tab = add_line(
                cw,
                new_line,
                no_line,
                nb_tab,
                no_tab,
                no_tab,
                nb_space,
                block_spaces=block_spaces,
            )
            if status_no_tab >= 0:
                no_tab = status_no_tab

            last_nb_tab = nb_tab
            no_line += 1
    argument_print = ""
    if not line.endswith("\n"):
        # Remove last endline if missing, or if the file is empty
        argument_print = ", end=''"
    # Ignore last character, it's an empty space
    # TODO find another technique to support """, instead of using uuid
    cw.emit(
        f"print(cw.render()[:-1].replace('{unique_str}',"
        f' \'"""\'){argument_print})'
    )

    output = cw.render()
    if config.output:
        with open(config.output, "w") as file:
            file.write(output)
    else:
        print(output)


def add_line(
    cw,
    line,
    no_line,
    nb_indent,
    no_indent,
    init_no_intend,
    nb_space,
    deindent=False,
    block_spaces=None,
):
    """
    Write in cw the generator statements that emit one line
    :param cw: code_writer module
    :param line: line to write
    :param no_line: actual position of line, useful for debug
    :param nb_indent: number of indent to support, -1 for an empty line
    :param no_indent: actual indentation
    :param init_no_intend: initial indentation, can detect if new indent or use the last
    :param nb_space: more space to add
    :param deindent: the line comes back from a deeper level
    :param block_spaces: dict level -> extra spaces of the block open at
    that level in the generator, read and updated; shared across the lines
    of one file, empty by default
    :return: the actual no_indent
    """
    max_indent = 19
    if nb_indent > max_indent:
        print(f"Do not support more than {max_indent} indent.")
        sys.exit(-1)

    if nb_indent == -1:
        if no_indent > 0:
            cw.emit_raw(" " * no_indent * 4 + "cw.emit()\n")
            return no_indent
        else:
            cw.emit("cw.emit()")
            return 0
    if block_spaces is None:
        block_spaces = {}
    if no_indent != nb_indent:
        deindent = no_indent > nb_indent
        no_indent = nb_indent
    if nb_indent == 0:
        if nb_space:
            cw.emit(f"with cw.indent({nb_space}):")
            with cw.indent():
                cw.emit(f'cw.emit("{line}")')
        else:
            cw.emit(f'cw.emit("{line}")')
        return 0
    # The generator code of level n sits under n - 1 blocks of this cw. A
    # jump of more than one level reopens every block from the margin; the
    # last block takes the extra spaces of the line. A line that stays on
    # its level, or comes back to it, reopens the block when its extra
    # spaces differ from the ones the open block already adds.
    with contextlib.ExitStack() as blocks:
        for level in range(1, nb_indent):
            if nb_indent - 1 > init_no_intend:
                cw.emit("with cw.indent():")
                block_spaces[level] = 0
            blocks.enter_context(cw.indent())
        entered = no_indent != init_no_intend and not deindent
        if entered or block_spaces.get(nb_indent, 0) != nb_space:
            # The parent block already adds its own extra spaces
            width = 4 + nb_space - block_spaces.get(nb_indent - 1, 0)
            cw.emit(f"with cw.indent({width if width != 4 else ''}):")
            block_spaces[nb_indent] = nb_space
        with cw.indent():
            cw.emit(f'cw.emit("{line}")')
    return nb_indent


if __name__ == "__main__":
    main()
