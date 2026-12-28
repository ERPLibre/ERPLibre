#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

# Annotations différées : la migration charge ce module sous le Python
# d'Odoo 12 — 3.7 — où « dict | None » et « tuple[str, str] » n'existent
# pas encore. Sans ceci, l'annotation est ÉVALUÉE au chargement et la
# migration meurt sur un TypeError avant d'avoir rien fait.
from __future__ import annotations

import csv
import os
import pathlib
import webbrowser
from collections import OrderedDict
from typing import List

import git
import xmltodict
from colorama import Fore, Style
from git import Repo
from retrying import retry  # pip install retrying

from script.git.repo_url import (
    get_transformed_repo_info_from_url as _get_transformed_repo_info,
)
from script.git.repo_url import get_url as _get_url

EL_GITHUB_TOKEN = "EL_GITHUB_TOKEN"
DEFAULT_PROJECT_NAME = "ERPLibre"
DEFAULT_WEBSITE = "erplibre.ca"
DEFAULT_REMOTE_URL = "https://github.com/ERPLibre/ERPLibre.git"
# La liste des manifestes privés que la fusion lit, colonne « filepath ».
PRIVATE_MANIFEST_LIST = os.path.join("private", "default_git_manifest.csv")
# Les dépôts de addons_path que seul un manifeste privé déclare, un chemin
# relatif à la racine par ligne. Ignoré par private/.gitignore (conf/) et
# lu par script/generate_config.sh, qui est suivi : un chemin de dépôt
# privé n'entre jamais dans un fichier que le dépôt public publie.
PRIVATE_ADDONS_PATH_FILE = os.path.join("private", "conf", "addons_path_private.txt")
# Les listes des manifestes qu'ERPLibre déclare pour lui-même, hors versions
# d'Odoo : le mobile, le programme du deck, les jeux du Stream Deck et
# l'extension GNOME, entre autres.
DECLARED_MANIFEST_LISTS = tuple(
    os.path.join("conf", nom)
    for nom in (
        "git_manifest.csv",
        "git_manifest_mobile.csv",
        "git_manifest_streamdeck.csv",
        "git_manifest_erplibre_home.csv",
    )
)


class RepoAttrs(object):
    def __init__(self, **entries):
        self.__dict__.update(entries)


class GitTool:
    @property
    def default_project_name(self):
        return DEFAULT_PROJECT_NAME

    @property
    def default_website(self):
        return DEFAULT_WEBSITE

    @property
    def default_remote_url(self):
        return DEFAULT_REMOTE_URL

    @property
    def default_branch(self):
        return self.odoo_version

    @property
    def odoo_version(self):
        with open(".odoo-version", "r") as f:
            default_branch = f.readline()
        return default_branch

    @property
    def odoo_version_long(self):
        return f"odoo{self.odoo_version}"

    @staticmethod
    def get_url(url: str) -> tuple[str, str, str]:
        """
        Transform an url in git and https.
        :param url: The url to transform in https and git
        :return: (url, url_https, url_git)
        """
        return _get_url(url)

    def get_transformed_repo_info_from_url(
        self,
        url: str,
        repo_path: str = ".",
        get_obj: bool = True,
        is_submodule: bool = True,
        organization_force: str = None,
        sub_path: str = "addons",
        revision: str = "",
        clone_depth: str = "",
    ) -> object:
        return _get_transformed_repo_info(
            url=url,
            repo_path=repo_path,
            get_obj=get_obj,
            is_submodule=is_submodule,
            organization_force=organization_force,
            sub_path=sub_path,
            revision=revision,
            clone_depth=clone_depth,
            repo_attrs_class=RepoAttrs,
        )

    def get_repo_info(
        self,
        repo_path: str = ".",
        add_root: bool = False,
        is_manifest: bool = True,
        filter_group=None,
    ):
        if is_manifest:
            return self.get_repo_info_manifest_xml(
                repo_path=repo_path,
                add_root=add_root,
                filter_group=filter_group,
            )
        return self.get_repo_info_submodule(repo_path=repo_path, add_root=add_root)

    def _with_root_repo(self, repos: list, repo_path: str, add_root: bool) -> list:
        """`repos` précédée du dépôt racine si `add_root`, puis triée.

        TOUS les chemins de sortie passent par ici. Le dépôt racine ne
        dépend ni du manifeste ni des sous-modules : un retour anticipé qui
        saute cette étape rend une liste VIDE alors que la racine était
        demandée, et l'appelant en conclut qu'il n'a rien à faire. Sur un
        checkout sans `.repo`, le remote du dépôt principal n'était alors
        jamais changé, sans qu'aucun message ne le signale.

        Une origine absente vaut l'URL par défaut plutôt qu'une exception :
        la liste sert à RÉÉCRIRE les remotes, et un dépôt sans origine est
        précisément un de ceux qu'on vient corriger.
        """
        if not add_root:
            return sorted(repos, key=lambda k: k.get("name"))
        repo_root = Repo(repo_path)
        try:
            url = repo_root.git.remote("get-url", "origin")
        except Exception:
            print(
                f"{Fore.YELLOW}WARNING{Style.RESET_ALL}: Missing origin"
                f" remote, use default url {DEFAULT_REMOTE_URL}. Suggest"
                " to add a remote origin: \n> git remote add origin"
                f" {DEFAULT_REMOTE_URL}"
            )
            url = DEFAULT_REMOTE_URL
        url, url_https, url_git = self.get_url(url)
        repos.insert(
            0,
            {
                "url": url,
                "url_https": url_https,
                "url_git": url_git,
                "path": repo_path,
                "name": "",
            },
        )
        return sorted(repos, key=lambda k: k.get("name"))

    def get_repo_info_submodule(
        self, repo_path: str = ".", add_root: bool = False
    ) -> list:
        """
        Get information about submodule from repo_path
        :param repo_path: path of repo to get information about submodule
        :param add_root: add information about root repository
        :return:
        [{
            "url": original_url,
            "url_https": url in https,
            "url_git": url in git,
            "path": path of the submodule
            "relative_path": relative path of the submodule
            "name": name of the submodule
        }]
        """
        filename = os.path.join(repo_path, ".gitmodules")
        repos = []
        with open(filename) as file:
            txt = file.readlines()

        name = ""
        url = ""
        line_number = 0
        first_execution = True
        for line in txt:
            line_number += 1
            if line[:12] == '[submodule "':
                if not first_execution:
                    data = {
                        "url": url,
                        "url_https": url_https,
                        "url_git": url_git,
                        "path": path,
                        "relative_path": os.path.join(repo_path, path),
                        "name": name,
                    }
                    repos.append(data)
                name = line[12:-3]
                first_execution = False
                continue
            elif line[:7] == "\turl = ":
                url = line[7:-1]
                url, url_https, url_git = self.get_url(url)
                continue
            elif line[:8] == "\tpath = ":
                path = line[8:-1]
            else:
                if not line.strip():
                    continue
                raise Exception(".gitmodules seems not correctly formatted.")

        if not first_execution:
            # Get last item
            data = {
                "url": url,
                "url_https": url_https,
                "url_git": url_git,
                "path": path,
                "relative_path": os.path.join(repo_path, path),
                "name": name,
            }
            repos.append(data)

        return self._with_root_repo(repos, repo_path, add_root)

    def add_declared_repos(self, repos: list, repo_path: str = ".") -> list:
        """`repos` complétée des projets des manifestes que nomment
        DECLARED_MANIFEST_LISTS, présents sur le disque comme dépôt git et
        absents de `repos`, puis triée par nom.

        Le manifeste local ne liste que ce que Google Repo a synchronisé à
        sa dernière exécution. Un checkout sans .repo, ou dont le manifeste
        local est antérieur à un projet, porte pourtant ce projet quand
        install_erplibre_home.sh l'a cloné : le programme du deck et les jeux
        du Stream Deck dans script/stream_deck/deck et
        script/stream_deck/games, notamment. Un projet absent du disque, ou
        un répertoire sans .git, n'est pas ajouté.
        """
        connus = {repo.get("name") for repo in repos}
        manifestes = []
        for liste in DECLARED_MANIFEST_LISTS:
            try:
                with open(os.path.join(repo_path, liste), encoding="utf-8") as fh:
                    for ligne in csv.DictReader(fh):
                        if ligne.get("filepath") not in manifestes:
                            manifestes.append(ligne.get("filepath") or "")
            except OSError:
                continue
        for manifeste in manifestes:
            fichier = os.path.join(repo_path, manifeste)
            if not manifeste or not os.path.isfile(fichier):
                continue
            remotes, projects, _default = self.get_manifest_xml_info(filename=fichier)
            for project in projects.values():
                path = project.get("@path")
                if not path or path in connus:
                    continue
                if not os.path.exists(os.path.join(repo_path, path, ".git")):
                    continue
                remote = remotes.get(project.get("@remote")) or {}
                url = f"{remote.get('@fetch', '')}{project.get('@name')}"
                url, url_https, url_git = self.get_url(url)
                repos.append(
                    {
                        "url": url,
                        "url_https": url_https,
                        "url_git": url_git,
                        "path": path,
                        "relative_path": os.path.join(repo_path, path),
                        "name": path,
                        "group": project.get("@groups"),
                    }
                )
                connus.add(path)
        return sorted(repos, key=lambda k: k.get("name"))

    def get_repo_info_manifest_xml(
        self, repo_path: str = ".", add_root: bool = False, filter_group=None
    ) -> list:
        """
        Get information about manifest of Repo from repo_path
        :param repo_path: path of repo to get information about submodule
        :param add_root: add information about root repository
        :param filter_group: filter manifest by group if exist, separate by comma for multiple group
        :return:
        [{
            "url": original_url,
            "url_https": url in https,
            "url_git": url in git,
            "path": path of the submodule
            "relative_path": relative path of the submodule
            "name": name of the submodule
        }]
        """
        filter_groups = filter_group.split(",") if filter_group else []
        manifest_file = self.get_manifest_file(repo_path=repo_path)
        if not manifest_file:
            return self._with_root_repo([], repo_path, add_root)
        if os.path.isabs(manifest_file):
            # This is a absolute path
            filename = manifest_file
        else:
            filename = os.path.normpath(os.path.join(repo_path, manifest_file))
        repos = []
        with open(filename) as xml:
            xml_as_string = xml.read()
            xml_dict = xmltodict.parse(xml_as_string)
            manifest_data = xml_dict.get("manifest")
        if not manifest_data:
            return self._with_root_repo([], repo_path, add_root)
        if manifest_data.get("default"):
            default_remote = manifest_data.get("default").get("@remote")
        else:
            default_remote = None
        remotes = manifest_data.get("remote")
        if type(remotes) is dict:
            remotes = [remotes]
        projects = manifest_data.get("project")
        if type(projects) is dict:
            projects = [projects]
        remotes_by_name = {a.get("@name"): a.get("@fetch") for a in remotes}
        for project in projects:
            groups = project.get("@groups")
            project_groups = groups.split(",") if groups else []
            for group in project_groups:
                if filter_groups and group not in filter_groups:
                    continue
                else:
                    break
            else:
                continue

            # get name and remote .git
            path = project.get("@path")
            name = path
            url_prefix = remotes_by_name.get(project.get("@remote"))
            if not url_prefix:
                # get default remote
                url_prefix = remotes_by_name.get(default_remote)
            url = f"{url_prefix}{project.get('@name')}"
            url, url_https, url_git = self.get_url(url)
            data = {
                "url": url,
                "url_https": url_https,
                "url_git": url_git,
                "path": path,
                "relative_path": os.path.join(repo_path, path),
                "name": name,
                "group": groups,
            }
            repos.append(data)

        return self._with_root_repo(repos, repo_path, add_root)

    def get_manifest_xml_info(
        self, repo_path: str = ".", filename=None, add_root: bool = False
    ) -> list:
        """
        Get contain of manifest
        :param repo_path: path of repo to get information about submodule
        :param filename: manifest filename. Default none, or use this instead use repo_path
        :param add_root: add information about root repository
        :return: remotes_by_name, projects_by_name, default_remote

        """
        if filename is None:
            manifest_file = self.get_manifest_file(repo_path=repo_path)
            filename = os.path.normpath(os.path.join(repo_path, manifest_file))
        with open(filename) as xml:
            xml_as_string = xml.read()
            xml_dict = xmltodict.parse(xml_as_string)
            manifest_data = xml_dict.get("manifest")
        if not manifest_data:
            return {}, {}, None
        default_remote = manifest_data.get("default")
        remotes = manifest_data.get("remote")
        if type(remotes) is dict:
            remotes = [remotes]
        projects = manifest_data.get("project")
        if type(projects) is dict:
            projects = [projects]
        if remotes:
            remotes_by_name = {a.get("@name"): a for a in remotes}
        else:
            remotes_by_name = {}
        if projects:
            projects_by_name = {a.get("@name"): a for a in projects}
        else:
            projects_by_name = {}
        return remotes_by_name, projects_by_name, default_remote

    @staticmethod
    def get_project_config(repo_path="."):
        """
        Get information about configuration in env_var.sh
        :param repo_path: path of repo to get information env_var.sh
        :return:
        {
            EL_GITHUB_TOKEN: TOKEN,
        }
        """
        filename = os.path.join(repo_path, "env_var.sh")
        with open(filename) as file:
            txt = file.readlines()
        txt = [a[:-1] for a in txt if "=" in a]

        filter_keys = [EL_GITHUB_TOKEN]
        config = {}
        # Take filtered value and get bash string values
        for key in filter_keys:
            for line in txt:
                if key in line:
                    parts = line.split("=")
                    if len(parts) > 1:
                        config[EL_GITHUB_TOKEN] = line.split("=")[1][1:-1]
        return config

    @staticmethod
    def open_repo_web_browser(repo_info):
        url = repo_info.get("url_https")
        if url:
            webbrowser.open_new_tab(url)

    @staticmethod
    def _manifest_project_paths(filenames):
        """Les « path » des <project> des fichiers `filenames` qui existent.
        Un fichier illisible ne compte pas : il n'ajoute aucun chemin."""
        paths = set()
        for filename in filenames:
            try:
                with open(filename) as xml:
                    manifest_data = xmltodict.parse(xml.read()).get("manifest")
            except (OSError, xmltodict.expat.ExpatError):
                continue
            projects = (manifest_data or {}).get("project") or []
            if isinstance(projects, dict):
                projects = [projects]
            paths.update(p.get("@path") for p in projects if p.get("@path"))
        return paths

    def private_only_paths(self, repo_path="."):
        """Les chemins de projet que déclarent les manifestes privés (ceux de
        private/default_git_manifest.csv) et qu'aucun manifeste de
        manifest/ ne déclare : ceux qu'un fichier suivi ne doit pas nommer."""
        csv_path = os.path.join(repo_path, PRIVATE_MANIFEST_LIST)
        privates = []
        if os.path.isfile(csv_path):
            with open(csv_path, newline="") as f:
                privates = [
                    os.path.join(repo_path, row["filepath"])
                    for row in csv.DictReader(f)
                    if row.get("filepath")
                ]
        public_dir = os.path.join(repo_path, "manifest")
        publics = (
            [
                os.path.join(public_dir, name)
                for name in os.listdir(public_dir)
                if name.endswith(".xml")
            ]
            if os.path.isdir(public_dir)
            else []
        )
        return self._manifest_project_paths(privates) - self._manifest_project_paths(
            publics
        )

    def paths_without_version_group(self, repo_path="."):
        """Les projets sous odoo<V>/addons/ dont « groups » ne porte pas
        odoo<V>, triés. get_repo_info les écarte, donc addons_path aussi :
        le module y est introuvable sans qu'aucune erreur ne le dise."""
        manifest_file = self.get_manifest_file(repo_path=repo_path)
        if not manifest_file:
            return []
        if not os.path.isabs(manifest_file):
            manifest_file = os.path.join(repo_path, manifest_file)
        version = self.odoo_version_long
        prefix = f"{version}/addons/"
        res = []
        try:
            with open(manifest_file) as xml:
                manifest_data = xmltodict.parse(xml.read()).get("manifest")
        except (OSError, xmltodict.expat.ExpatError):
            return []
        projects = (manifest_data or {}).get("project") or []
        if isinstance(projects, dict):
            projects = [projects]
        for project in projects:
            path = project.get("@path") or ""
            groups = (project.get("@groups") or "").split(",")
            if path.startswith(prefix) and version not in groups:
                res.append(path)
        return sorted(res)

    def private_paths_not_merged(self, repo_path="."):
        """Les projets sous odoo<V>/addons/ que seul un manifeste privé
        déclare et que le manifeste fusionné (get_manifest_file) ne porte
        pas encore, triés. get_repo_info ne lit que la fusion : un tel dépôt
        sort d'addons_path tant que la fusion n'est pas régénérée."""
        manifest_file = self.get_manifest_file(repo_path=repo_path)
        if not manifest_file:
            return []
        if not os.path.isabs(manifest_file):
            manifest_file = os.path.join(repo_path, manifest_file)
        prefix = f"{self.odoo_version_long}/addons/"
        merged = self._manifest_project_paths([manifest_file])
        return sorted(
            path
            for path in self.private_only_paths(repo_path)
            if path.startswith(prefix) and path not in merged
        )

    def generate_generate_config(
        self,
        repo_path=".",
        filter_group=None,
        extra_path=None,
        ignore_odoo_path=None,
        add_repos=None,
        whitelist=None,
    ):
        """Réécrit la liste des dépôts de addons_path de
        script/generate_config.sh, et PRIVATE_ADDONS_PATH_FILE.

        Un dépôt que seul un manifeste privé déclare va dans le second, que
        generate_config.sh lit à la suite de sa liste : le premier est suivi
        et public. Le second est supprimé quand aucun dépôt privé ne reste,
        pour qu'un dépôt retiré ne reste pas dans addons_path.
        """
        filename_locally = os.path.join(repo_path, "script/generate_config.sh")
        if not filter_group:
            filter_group = self.odoo_version_long
        for path in self.paths_without_version_group(repo_path):
            print(
                f"{Fore.YELLOW}WARNING{Style.RESET_ALL}: {path} has no group"
                f" {self.odoo_version_long} in its manifest and is left out of"
                f' addons_path: add groups="addons,{self.odoo_version_long}"'
                " to its <project>."
            )
        for path in self.private_paths_not_merged(repo_path):
            print(
                f"{Fore.YELLOW}WARNING{Style.RESET_ALL}: {path} is in a private"
                " manifest but not in the merged manifest and is left out of"
                " addons_path: run script/git/manifest_repo.py sync"
                f" {path}, or make repo_configure_all FREEZE=1 on a frozen"
                " checkout."
            )
        private_paths = self.private_only_paths(repo_path)
        private_results = []
        all_repos = self.get_repo_info(repo_path=repo_path, filter_group=filter_group)
        if whitelist:
            repos = []
            for repo in all_repos:
                if repo.get("path") in whitelist or repo.get("path") in add_repos:
                    repos.append(repo)
        else:
            repos = all_repos
        results = []
        # Each path enters addons_path once. The header line already holds
        # addons/addons, unless ignore_odoo_path empties it: a manifest that
        # declares that path would otherwise write it a second time.
        # generate_config.sh defines EL_HOME_ODOO_PROJECT as
        # ${EL_HOME}/odoo${EL_ODOO_VERSION}, the prefix of the header line.
        deja = set()
        if not ignore_odoo_path:
            deja.add("${EL_HOME_ODOO_PROJECT}/addons/addons")
        if not repos:
            print(
                f"{Fore.YELLOW}WARNING{Style.RESET_ALL}: List of repo is empty when write generate_config."
            )
        for repo in repos:
            update_repo = repo.get("path")
            # Exception, ignore addons/OCA_web and root
            if update_repo in ["addons/OCA_web", "odoo", "image_db"]:
                continue
            # The addons_path line written below already lists
            # odoo<version>/addons/addons, unless ignore_odoo_path empties
            # it: listing the repository again would name it twice.
            if not ignore_odoo_path and update_repo == os.path.join(
                self.odoo_version_long, "addons", "addons"
            ):
                continue
            # groups = repo.get("group")
            # Use variable instead of hardcoded path
            if update_repo.startswith(os.path.join(self.odoo_version_long, "addons")):
                path_parts = update_repo.split("/", 1)
                update_repo = f"${{EL_HOME_ODOO_PROJECT}}/" + path_parts[1]
                if update_repo in deja:
                    continue
                deja.add(update_repo)
                if repo.get("path") in private_paths:
                    private_results.append(repo.get("path"))
                    continue
                # str_repo = (
                #     f'    printf "${{EL_HOME}}/{update_repo}," >> '
                #     '"${EL_CONFIG_FILE}"\n'
                # )
                str_repo = f'    printf "{update_repo}," >> "${{EL_CONFIG_FILE}}"\n'
                # Ignore repo if not starting by addons
                # if update_repo.startswith("addons"):
                #     lst_result.append(str_repo)
                results.append(str_repo)
        if extra_path:
            for each_extra_path in extra_path.strip().split(","):
                if each_extra_path in deja:
                    continue
                deja.add(each_extra_path)
                str_repo = f'    printf "{each_extra_path}," >> "${{EL_CONFIG_FILE}}"\n'
                results.append(str_repo)
        with open(filename_locally) as file:
            all_lines = file.readlines()
        # search place to add/replace lines
        index = 0
        find_index = False
        index_find = 0
        for line in all_lines:
            if line.startswith('printf "addons_path = '):
                if ignore_odoo_path:
                    new_line = 'printf "addons_path = " >> "${EL_CONFIG_FILE}"\n'
                else:
                    new_line = 'printf "addons_path = ${EL_HOME_ODOO}/addons,${EL_HOME_ODOO}/odoo/addons,${EL_HOME}/odoo${EL_ODOO_VERSION}/addons/addons," >> "${EL_CONFIG_FILE}"\n'

                all_lines[index] = new_line
            if (
                not find_index
                and 'if [[ ${EL_MINIMAL_ADDONS} = "False" ]]; then\n' == line
            ):
                index_find = index + 1
                for insert_line in results:
                    all_lines.insert(index_find, insert_line)
                    index_find += 1
                if not results:
                    all_lines.insert(index_find, '\tprintf ""\n')
                    index_find += 1
                find_index = True
                # Delete all next line until meet fi
            if find_index and "fi\n" == line:
                # slice it
                all_lines = all_lines[0:index_find] + all_lines[index:]
                break
            index += 1

        if not find_index:
            print(
                f"ERROR cannot regenerate file {filename_locally}, "
                "did you change the header?"
            )

        # create file
        with open(filename_locally, mode="w") as file:
            file.writelines(all_lines)

        private_file = os.path.join(repo_path, PRIVATE_ADDONS_PATH_FILE)
        if private_results:
            os.makedirs(os.path.dirname(private_file), exist_ok=True)
            with open(private_file, mode="w") as file:
                file.writelines(f"{path}\n" for path in private_results)
        elif os.path.isfile(private_file):
            os.remove(private_file)

    @staticmethod
    def str_insert(source_str, insert_str, pos):
        return source_str[:pos] + insert_str + source_str[pos:]

    def generate_repo_manifest(
        self,
        repo_list: List[RepoAttrs] = [],
        output: str = "",
        remotes_config={},
        projects_config={},
        default_remote=None,
        keep_original=False,
        default_branch=None,
    ):
        """
        Generate repo manifest
        :param repo_list: optional, update manifest with list_repo
        :param output: filename to write output
        :param remotes_config: dict of remote information
        :param projects_config: dict of project information
        :param default_remote: dict of default remote
        :param keep_original: if True, can manage multiple organization with same name,
           but with different fetch url
        :param default_branch: default branch name
        :return:
        """
        remote_entries = []
        remote_names = []
        project_entries = []
        project_names = []
        default_entries = []

        # Fill with configuration
        for entry in remotes_config.values():
            remote_name = entry.get("@name")
            if remote_name not in remote_names:
                remote_entries.append(
                    OrderedDict(
                        [
                            ("@name", remote_name),
                            ("@fetch", entry.get("@fetch")),
                        ]
                    )
                )
                remote_names.append(remote_name)
        for entry in projects_config.values():
            project_attrs = [
                ("@name", entry.get("@name")),
                ("@path", entry.get("@path")),
            ]
            if "@remote" in entry:
                project_attrs.append(("@remote", entry.get("@remote")))
            if "@revision" in entry:
                project_attrs.append(("@revision", entry.get("@revision")))
            if "@clone-depth" in entry:
                project_attrs.append(("@clone-depth", entry.get("@clone-depth")))
            if "@groups" in entry:
                project_attrs.append(("@groups", entry.get("@groups")))
            if "@upstream" in entry:
                project_attrs.append(("@upstream", entry.get("@upstream")))
            if "@dest-branch" in entry:
                project_attrs.append(("@dest-branch", entry.get("@dest-branch")))
            # La provenance d'un fork, que git-repo ne sait pas exprimer.
            # « @upstream » et « @dest-branch » portent NOTRE branche, et
            # la fusion avec « --freeze » les remplit toutes deux de cette
            # branche : celle dont le fork DESCEND n'y tiendrait pas.
            # git-repo ignore un attribut qu'il ne connaît pas — son parseur
            # est une chaîne de tests sans rejet final — donc ces trois-là
            # traversent un « repo sync » sans rien casser.
            # « @fork-upstream-name » ne paraît que sur un fork RENOMMÉ,
            # où le nom du dépôt amont diffère de celui du fork.
            # « @fork-upstream » absent alors que « @fork-upstream-remote »
            # est présent dit que l'amont ne porte AUCUNE branche pour cette
            # version d'Odoo, ce qui n'est pas la même chose qu'un amont
            # inconnu.
            for attr in (
                "@fork-upstream-remote",
                "@fork-upstream-name",
                "@fork-upstream",
            ):
                if attr in entry:
                    project_attrs.append((attr, entry.get(attr)))

            project_entries.append(OrderedDict(project_attrs))
            project_names.append(entry.get("@name"))

        for repo in repo_list:
            if not repo.is_submodule:
                # Default
                if default_entries:
                    raise Exception(
                        "Cannot have many root repo. "
                        "Validate why 2 or more is not submodule."
                    )
                default_entries.append(
                    OrderedDict(
                        [
                            ("@remote", repo.original_organization),
                            ("@revision", default_branch),
                            ("@sync-j", "4"),
                            ("@sync-c", "true"),
                        ]
                    )
                )
            else:
                if keep_original and repo.project_name not in projects_config:
                    # Exception, create a new remote to keep tracking on original
                    original_organization = f"{repo.original_organization}_origin"
                else:
                    original_organization = repo.original_organization
                # Add remote, only unique remote
                if original_organization not in remote_names:
                    remote_entries.append(
                        OrderedDict(
                            [
                                ("@name", original_organization),
                                ("@fetch", repo.url_https_organization + "/"),
                            ]
                        )
                    )
                    remote_names.append(repo.original_organization)
                # Add project, only unique project
                if repo.project_name not in project_names:
                    project_names.append(repo.project_name)
                    project_attrs = [
                        ("@name", repo.project_name),
                        ("@path", repo.path),
                        ("@remote", original_organization),
                    ]
                    if repo.revision:
                        project_attrs.append(("@revision", repo.revision))
                    if repo.clone_depth:
                        project_attrs.append(("@clone-depth", repo.clone_depth))
                    if repo.sub_path == "addons":
                        project_attrs.append(("@groups", "addons"))
                    else:
                        project_attrs.append(("@groups", "odoo"))
                    project_entries.append(OrderedDict(project_attrs))

        if default_remote and not default_entries:
            default_entries.append(
                OrderedDict(
                    [
                        ("@remote", default_remote.get("@remote")),
                        ("@revision", default_branch),
                        ("@sync-j", "4"),
                        ("@sync-c", "true"),
                    ]
                )
            )

        # Order in alphabetic
        sorted_remotes = sorted(remote_entries, key=lambda key: key.get("@name"))
        sorted_defaults = sorted(default_entries, key=lambda key: key.get("@remote"))
        sorted_projects = sorted(
            project_entries,
            key=lambda key: key.get("@name") + key.get("@path"),
        )

        manifest_dict = OrderedDict(
            [
                (
                    "manifest",
                    OrderedDict(
                        [
                            ("remote", sorted_remotes),
                            ("default", sorted_defaults),
                            ("project", sorted_projects),
                        ]
                    ),
                )
            ]
        )
        str_xml_text = xmltodict.unparse(manifest_dict, pretty=True)

        pos_insert = str_xml_text.rfind("</remote>")
        if pos_insert >= 0:
            pos_insert += len("</remote>")
            str_xml_text = self.str_insert(str_xml_text, "\n  ", pos_insert)

        pos_insert = str_xml_text.rfind("</default>")
        if pos_insert >= 0:
            pos_insert += len("</default>")
            str_xml_text = self.str_insert(str_xml_text, "\n  ", pos_insert)

        # pos_insert = str_xml_text.rfind("</project>")
        # if pos_insert:
        #     pos_insert += len("</project>")
        # str_xml_text = self.str_insert(str_xml_text, "\n  ", pos_insert)

        str_xml_text = str_xml_text.replace("></remote", "/")
        str_xml_text = str_xml_text.replace("></default", "/")
        str_xml_text = str_xml_text.replace("></project", "/")
        str_xml_text = str_xml_text.replace('encoding="utf-8"', 'encoding="UTF-8"')
        str_xml_text = str_xml_text.replace("\t", "  ")

        # create file
        output_dirname = os.path.dirname(output)
        if not os.path.exists(output_dirname):
            pathlib.Path(output_dirname).mkdir(parents=True, exist_ok=True)
        if output:
            with open(output, mode="w") as file:
                file.writelines(str_xml_text + "\n")
        else:
            print(str_xml_text + "\n")

    def get_manifest_file(self, repo_path: str = "."):
        """
        Find .repo and return default manifest file.
        :param repo_path: path to search .repo
        :return: manifest file used for Repo
        """
        file = os.path.join(
            repo_path, ".repo", "local_manifests", "erplibre_manifest.xml"
        )
        if os.path.exists(file):
            return file
        file = os.path.join(repo_path, ".repo/manifest.xml")
        if not os.path.exists(file):
            return ""
        with open(file) as xml:
            xml_as_string = xml.read()
            xml_dict = xmltodict.parse(xml_as_string)
            manifest_filename = xml_dict.get("manifest").get("include").get("@name")
        return manifest_filename

    def get_matching_repo(
        self,
        actual_repo=".",
        repo_compare_to=".",
        force_normalize_compare=False,
        sync_with_submodule=False,
    ):
        """
        Compare repo with .gitmodules files
        :param actual_repo:
        :param repo_compare_to:
        :param force_normalize_compare: update name of compare repo
        :param sync_with_submodule: force use submodule with repo_compare_to
        :return: (list of matches, list of missing, list of more)
        """
        actual_repos = self.get_repo_info_manifest_xml(actual_repo)
        actual_by_name = {a.get("name"): a for a in actual_repos}

        actual_adapted = {
            key[key.find("_") + 1 :]: item for key, item in actual_by_name.items()
        }
        set_actual_repo = set(actual_adapted.keys())

        compare_repos = self.get_repo_info(
            repo_compare_to, is_manifest=not sync_with_submodule
        )
        if force_normalize_compare:
            for repo_info in compare_repos:
                url_https = repo_info.get("url_https")
                url_split = url_https.split("/")
                organization = url_split[3]
                repo_name = url_split[4]
                if repo_name[-4:] == ".git":
                    repo_name = repo_name[:-4]
                # name = f"addons/{organization}_{repo_name}"
                name = f"{repo_name}"
                repo_info["name"] = name

        compare_by_name = {a.get("name"): a for a in compare_repos}
        set_compare = set(compare_by_name.keys())

        same_names = set_actual_repo.intersection(set_compare)
        missing_names = set_compare.difference(set_actual_repo)
        extra_names = set_actual_repo.difference(set_compare)
        print(
            f"Has {len(same_names)} sames, "
            f"{len(missing_names)} missing, "
            f"{len(extra_names)} more."
        )

        matches = []
        for key in same_names:
            matches.append((actual_adapted[key], compare_by_name[key]))

        return matches, missing_names, extra_names

    @staticmethod
    def sync_to(result, checkout_when_diff=False):
        compared_repos, missing_repos, extra_repos = result
        total = len(missing_repos)
        if total:
            print(f"\nList of missing : {total}")
            i = 0
            for info in missing_repos:
                i += 1
                print(f"Nb element {i}/{total}")
                print(f"Missing '{info}'")

        total = len(extra_repos)
        if total:
            print(f"\nList of over : {total}")
            i = 0
            for info in extra_repos:
                i += 1
                print(f"Nb element {i}/{total}")
                print(f"Missing '{info}'")

        total = len(compared_repos)
        print(f"\nList of normalize : {total}")
        same = []
        diffs = []
        i = 0
        for original, compare_to in compared_repos:
            i += 1
            print(f"Nb element {i}/{total}")
            repo_original = Repo(original.get("relative_path"))
            commit_original = repo_original.head.object.hexsha
            repo_compare = Repo(compare_to.get("relative_path"))
            commit_compare = repo_compare.head.object.hexsha
            if commit_original != commit_compare:
                print(
                    f"DIFF - {original.get('name')} - O {commit_original} - "
                    f"R {commit_compare}"
                )
                diffs.append((original, compare_to))
                if checkout_when_diff:
                    # Update all remote
                    for remote in repo_original.remotes:
                        retry(
                            wait_exponential_multiplier=1000,
                            stop_max_delay=15000,
                        )(remote.fetch)()
                    repo_original.git.checkout(commit_compare)
            else:
                print(f"SAME - {original.get('name')}")
                same.append((original, compare_to))
        print(f"finish same {len(same)}, diff {len(diffs)}")
