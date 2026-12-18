#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Exécution › Déployer › ERPLibre : poser un ERPLibre sur cette machine
ou sur un hôte de ~/.ssh/config, et l'exécuteur qui atteint une cible.

Les verdicts et les blocs shell viennent de `erplibre_target`, sans phrase :
ce fichier pose les questions, montre la commande, exige le chemin retapé et
lance. `_cible_executer` sert aussi au transfert de la configuration IA
(`assistant_menu.py`), qui atteint une cible par le même chemin de code.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
`ERPLIBRE_GIT_URL`, `ERPLIBRE_ODOO_TARGET` et `_ssh_config_hosts` viennent de
`todo.py`, `_qemu_c_env` de `qemu_manage.py`.
"""

from __future__ import annotations

import subprocess

import click

from script.todo import erplibre_target
from script.todo.todo_i18n import t

# Le délai de connexion de ssh, en secondes. L'exécuteur ajoute une marge
# au délai total pour que ssh rende son propre verdict avant d'être tué.
CONNEXION_SSH = 20


class ErplibreTargetMenuMixin:
    def _deploy_erplibre(self):
        """Poser un ERPLibre sur cette machine ou sur un hôte de ~/.ssh/config.

        Tout se demande AVANT de rien lancer — la cible, la méthode, le
        chemin, la branche — pour qu'une pose qui dure de longues minutes
        tourne ensuite sans surveillance.

        Le chemin visé doit être libre : une installation déjà là se
        réinstalle par `SSH (hôte distant) › SSH - Installer ERPLibre`, qui
        travaille dans un checkout existant.
        """
        cible = self._deploy_cible()
        if cible is None:
            return
        # La sonde AVANT la méthode : le verdict ne dépend pas d'elle, et un
        # chemin occupé refuse alors sans avoir fait répondre à trois écrans.
        if not self._deploy_libre(cible):
            return
        methode = self._deploy_methode()
        if methode is None:
            return
        commande = self._deploy_commande(cible, methode)
        print(f"{t('Will execute:')} {commande}")
        # L'invite nomme ce qui va réellement se faire : un clone seul
        # n'installe rien.
        if methode[0] == "clone_seul":
            invite = t("Type the target path in full to clone there:")
        else:
            invite = t("Type the target path in full to install there:")
        try:
            frappe = click.prompt(invite, prompt_suffix=" ").strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if frappe != cible.path:
            print(t("Destination not retyped — nothing was sent."))
            return
        code = self.execute.exec_command_live(
            commande, source_erplibre=False, single_source_erplibre=True
        )
        # La garde rejouée dans le bloc sort en 3, une pose ratée sort
        # autrement : aucun des deux ne laisse une installation prête.
        if code:
            print(f"⛔ {t('The install failed.')}")
            return
        print(f"✅ {erplibre_target.resume(cible)}")
        if methode[0] == "clone_seul":
            print(t("Cloned only — the install remains to run there."))
            return
        # La configuration IA ne suit pas la pose : elle se copie, une fois
        # l'installation prête, par sa propre entrée.
        print(
            t(
                "To copy this AI configuration there: Assistant › AI › LLM servers ›"
                " Copy this AI configuration to another installation."
            )
        )

    def _deploy_cible(self):
        """Où poser : un chemin d'ici, ou un hôte de ~/.ssh/config.

        Rend une `erplibre_target.Cible`, ou None quand l'utilisateur
        renonce. L'alias choisi n'est jamais résolu en adresse : ssh lit
        lui-même l'utilisateur, le port et le ProxyJump de son entrée.
        """
        choices = [
            {"section": t("Target")},
            {"prompt_description": t("A path on this machine")},
            {"prompt_description": t("A host of ~/.ssh/config")},
        ]
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        print()
        if status == "1":
            alias = ""
        elif status == "2":
            alias = self._deploy_cible_alias()
            if not alias:
                return None
        else:
            if status != "0":
                print(t("Command not found !"))
            return None
        try:
            chemin = click.prompt(
                t("Path on the target"),
                default=erplibre_target.CHEMIN_DEFAUT,
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        if not chemin:
            print(t("Nothing to do."))
            return None
        if erplibre_target.tilde_etranger(chemin):
            # Personne ici ne sait où vit le compte d'autrui sur la cible :
            # la sonde et l'écriture cesseraient de juger le même répertoire.
            print(f"⛔ {t('Only ~/ is expanded — give a full path.')}")
            return None
        return erplibre_target.Cible(handle="cible-1", alias=alias, path=chemin)

    def _deploy_cible_alias(self):
        """L'alias choisi dans ~/.ssh/config, ou "" si l'on renonce.

        La lecture ne suit pas `Include` : un alias déclaré dans un fichier
        inclus n'apparaît pas ici, alors que ssh le résoudrait. L'écran
        accepte donc aussi un nom TAPÉ, faute de quoi une entrée parfaitement
        valide serait inatteignable.
        """
        alias = self._ssh_config_hosts()
        if not alias:
            print(t("~/.ssh/config absent — nothing to probe"))
        choices = [{"section": t("SSH")}] + [
            {"prompt_description": nom} for nom in alias
        ]
        choices.append({"prompt_description": t("Type a name")})
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return ""
        print()
        if status == "0":
            return ""
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return ""
        if 1 <= rang <= len(alias):
            return alias[rang - 1]
        if rang == len(alias) + 1:
            try:
                tape = click.prompt(t("Type a name")).strip()
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return ""
            # ssh n'accepte pas « -- » : un nom qui s'ouvre sur un tiret est
            # lu comme une option, et « -o ProxyCommand=… » exécuterait une
            # commande avant même que l'écran ait demandé confirmation.
            if tape.startswith("-"):
                print(f"⛔ {t('A name cannot begin with a dash.')}")
                return ""
            return tape
        print(t("Command not found !"))
        return ""

    def _deploy_methode(self):
        """Cloner et installer, recopier cet arbre et installer, ou cloner
        seulement. None si l'on renonce.

        Rend ("clone", branche), ("copie", "") ou ("clone_seul", branche).
        La copie emporte `.git`, sans quoi l'installation ne saurait pas
        résoudre la branche de son manifeste.
        """
        choices = [
            {"section": t("Install")},
            {"prompt_description": t("Clone from git")},
            {"prompt_description": t("Copy this checkout")},
            {"prompt_description": t("Clone only, without installing")},
        ]
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        print()
        if status == "2":
            return ("copie", "")
        if status in ("1", "3"):
            try:
                branche = click.prompt(
                    t("Branch to clone"),
                    default=erplibre_target.BRANCHE_DEFAUT,
                ).strip()
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return None
            genre = "clone" if status == "1" else "clone_seul"
            return (genre, branche or erplibre_target.BRANCHE_DEFAUT)
        if status != "0":
            print(t("Command not found !"))
        return None

    def _deploy_libre(self, cible):
        """Vrai quand le chemin est libre. Sonde AVANT toute écriture.

        Ce qui n'a pas été lu compte pour occupé : une sortie vide se produit
        aussi bien sur un hôte injoignable que sur une clé refusée, et aucun
        des deux ne prouve qu'il n'y a rien là-bas.
        """
        if cible.alias:
            code, sortie, _ = self._cible_executer(
                cible, erplibre_target.sonde_shell(cible.path), delai=32
            )
            etat = erplibre_target.lire_sonde(code, sortie)
            vus = erplibre_target.marqueurs_vus(sortie)
        else:
            etat = erplibre_target.etat_local(cible.path)
            vus = []
        if etat == erplibre_target.LIBRE:
            return True
        if etat == erplibre_target.MUET:
            avis = t("The probe said nothing — the path counts as occupied:")
            print(f"⛔ {avis} {cible.path}")
            return False
        if etat == erplibre_target.ERPLIBRE:
            trace = f" ({', '.join(vus)})" if vus else ""
            print(
                f"⛔ {t('An ERPLibre is already there — nothing was touched:')}"
                f" {cible.path}{trace}"
            )
            return False
        print(
            f"⛔ {t('Something is already there — nothing was touched:')} {cible.path}"
        )
        return False

    def _deploy_commande(self, cible, methode):
        """Le bloc shell qui posera l'installation.

        La copie vers un hôte distant part d'ICI : rsync pousse l'arbre, puis
        ssh lance l'installation là-bas. Le clone, avec ou sans installation,
        tourne entièrement chez la cible.
        """
        genre, branche = methode
        make = self.ERPLIBRE_ODOO_TARGET
        if genre in ("clone", "clone_seul"):
            bloc = erplibre_target.bloc_clone(
                cible.path,
                git_url=self.ERPLIBRE_GIT_URL,
                branche=branche,
                cible_make=make if genre == "clone" else None,
            )
            if cible.alias:
                return erplibre_target.bloc_distant(cible.alias, bloc)
            return bloc
        if cible.alias:
            return erplibre_target.bloc_copie(cible, cible_make=make)
        return erplibre_target.bloc_local_copie(cible.path, cible_make=make)

    def _cible_executer(self, cible, bloc, entree="", delai=120):
        """(code, sortie, erreur) d'un bloc exécuté chez la cible.

        Une cible locale passe par `bash -c`, un alias par ssh : le même
        bloc, et la seule différence est l'enveloppe. La charge éventuelle
        arrive sur l'ENTRÉE STANDARD et jamais dans un argument, qui se lit
        dans un journal comme dans la table des processus.

        `BatchMode` refuse toute question : un hôte qui demanderait un mot de
        passe bloquerait le menu sur une invite que personne ne voit venir.
        La commande part en UN SEUL argument, que l'interpréteur de là-bas
        relit une fois et une seule.

        La sortie STANDARD et l'erreur sont rendues séparément. Un
        avertissement de ssh — clé d'hôte apprise, bannière — sort sur
        l'erreur, et le confondre avec le texte d'un bloc laisserait un
        message étranger porter un marqueur. Un échec à lancer rend 255 et
        une sortie vide, que les lecteurs de verdict traitent comme un
        silence.
        """
        if cible.alias:
            argv = [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={CONNEXION_SSH}",
                cible.alias,
                bloc,
            ]
        else:
            argv = ["bash", "-c", bloc]
        try:
            res = subprocess.run(
                argv,
                input=entree,
                capture_output=True,
                text=True,
                timeout=delai,
                env=self._qemu_c_env(),
            )
        except (OSError, subprocess.SubprocessError) as souci:
            return 255, "", str(souci)
        return res.returncode, res.stdout, res.stderr
