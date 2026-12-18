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
        travaille dans un checkout existant. Seule exception, un arbre que
        porte encore le témoin d'une pose inachevée : il est à nous, et
        `_deploy_reprendre` y relance l'installation.
        """
        cible = self._deploy_cible()
        if cible is None:
            return
        # La sonde AVANT la méthode : le verdict ne dépend pas d'elle, et un
        # chemin occupé refuse alors sans avoir fait répondre à trois écrans.
        verdict, en_attente = self._deploy_libre(cible)
        if verdict == erplibre_target.EN_ATTENTE:
            self._deploy_reprendre(cible, en_attente)
            return
        if verdict != erplibre_target.LIBRE:
            return
        methode = self._deploy_methode()
        if methode is None:
            return
        if methode[0] == "copie" and not (
            self._deploy_copiable() and self._deploy_hors_source(cible)
        ):
            return
        commande = self._deploy_commande(cible, methode)
        print(f"{t('Will execute:')} {commande}")
        if methode[0] == "copie":
            self._deploy_non_envoye()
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
            self._deploy_echec(cible, code)
            return
        self._deploy_fini(cible, clone_seul=methode[0] == "clone_seul")

    def _deploy_temoin_reste(self, cible):
        """Vrai quand le chemin porte encore le témoin d'une pose inachevée,
        relu par la même sonde ; une sonde muette rend faux."""
        if cible.alias:
            _, sortie, _ = self._cible_executer(
                cible, erplibre_target.sonde_shell(cible.path), delai=32
            )
            return bool(erplibre_target.pose_en_attente(sortie))
        return bool(erplibre_target.pose_en_attente_locale(cible.path))

    def _deploy_echec(self, cible, code, reprise=False):
        """Dit l'échec d'une pose ou d'une reprise, d'après le chemin RELU.

        Le code de sortie ne suffit pas : un clone raté ne laisse rien, une
        connexion refusée non plus, et rsync sort lui aussi en 3. La façon
        de reprendre ne s'affiche donc que si le témoin est encore là. Une
        reprise sortie en 3 sans témoin est sa garde qui a renoncé : rien
        n'a été poussé ni installé ; une pose neuve sortie en 3 sans témoin
        est la garde de la pose qui a trouvé le chemin occupé, et rien n'a été
        tenté.
        """
        reste = self._deploy_temoin_reste(cible)
        if code == 3 and not reste:
            if reprise:
                avis = t(
                    "The path no longer carries an unfinished deploy"
                    " — nothing was sent:"
                )
            else:
                avis = t("Something is already there — nothing was touched:")
            print(f"⛔ {avis} {erplibre_target.lieu(cible)}")
            return
        print(f"⛔ {t('The install failed.')}")
        if reste:
            print(
                t(
                    "The tree stays there: run this menu again on the same path"
                    " to resume the install."
                )
            )

    def _deploy_fini(self, cible, clone_seul=False):
        """Ce qui s'affiche après une pose réussie, ou une reprise.

        La cible s'y nomme par `lieu`, l'écran étant le seul endroit où
        l'alias et le chemin ont le droit de paraître. Le renvoi à la copie de
        la configuration IA reprend le fil d'Ariane du menu et le libellé de
        son entrée, traduit par la même clé que le menu affiche.
        """
        print(f"✅ {erplibre_target.lieu(cible)}")
        if clone_seul:
            print(t("Cloned only — the install remains to run there."))
            return
        # La configuration IA ne suit pas la pose : elle se copie, une fois
        # l'installation prête, par sa propre entrée.
        renvoi = t(
            "To copy this AI configuration there: Assistant › IA › LLM › [7] {label}"
        )
        print(
            renvoi.format(label=t("Copy this AI configuration to another installation"))
        )

    def _deploy_copiable(self):
        """Vrai quand ce checkout peut être copié ; sinon le dit.

        Un worktree lié n'a qu'un fichier `.git` qui désigne le dépôt d'ici :
        copié, il ne mène à rien, et rien n'a encore été écrit.
        """
        if erplibre_target.depot_copiable("."):
            return True
        avis = t(
            "This checkout has no .git directory of its own (linked git"
            " worktree): its copy would point to a repository of this"
            " machine. Clone from git, or copy from the main checkout."
        )
        print(f"⛔ {avis}")
        return False

    def _deploy_hors_source(self, cible):
        """Vrai quand la copie n'écrit pas dans ce checkout ; sinon le dit.

        Une cible locale égale à cet arbre ou sous lui recevrait l'arbre en
        lui-même — un chemin relatif se résout sous la racine du checkout.
        Une cible distante n'est pas concernée. Rien n'a encore été écrit.
        """
        if cible.alias or not erplibre_target.dans_la_source(cible.path, "."):
            return True
        avis = t("The copy cannot go into this checkout itself — nothing was touched:")
        print(f"⛔ {avis} {cible.path}")
        return False

    def _deploy_non_envoye(self):
        """Ce que la copie n'envoie pas, en clair : la commande le porte en
        options de rsync, que personne ne relit motif par motif.

        Puis ce qu'elle envoie malgré `EXCLUS` : `.git` part avec toutes ses
        branches et tout son historique, et un fichier commité sous
        `private/` y reste lisible, même retiré de l'arbre de travail. Le
        nombre de ces fichiers, hors de ceux que le dépôt public versionne,
        se lit par `HISTORIQUE_PRIVE` ; un git qui ne répond pas laisse
        l'avertissement général seul. `.git/config` part aussi, avec les
        adresses des dépôts distants qu'il nomme, et une adresse peut porter
        un identifiant. L'avis précède le chemin à retaper, qui vaut
        confirmation.
        """
        print(
            f"{t('Not sent by the copy:')} {', '.join(erplibre_target.exclusions('.'))}"
        )
        print(
            t(
                "Sent with .git: every branch and the whole history, including"
                " what was ever committed under private/."
            )
        )
        print(
            t(
                "Sent with .git: .git/config and the remotes it names, whose"
                " URLs may embed credentials."
            )
        )
        try:
            res = subprocess.run(
                list(erplibre_target.HISTORIQUE_PRIVE),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            return
        if res.returncode:
            return
        prives = erplibre_target.prive_en_historique(res.stdout)
        if prives:
            avis = t(
                "file(s) committed under private/ are in the history of .git and"
                " reach the target with it. Clone from git to send none of them."
            )
            print(f"⚠ {len(prives)} {avis}")

    def _deploy_reprendre(self, cible, methode):
        """Reprendre la pose inachevée dont le témoin porte `methode`.

        Rien n'est recloné : l'arbre est déjà là. Une copie reprise le
        repousse d'ici, rsync complétant ce qu'une copie coupée a laissé, et
        un clone repris ne relance que l'installation, qui a pu échouer sur
        sudo, le réseau ou une dépendance. Le chemin se retape comme pour
        une pose, et le témoin ne part qu'avec le dernier `make` réussi : une
        reprise ratée se reprend à son tour.
        """
        avis = t(
            "A previous deploy stopped before the end of its install — its"
            " tree is kept:"
        )
        print(f"⚠ {avis} {cible.path}")
        copie = methode == erplibre_target.COPIE
        if copie and not (self._deploy_copiable() and self._deploy_hors_source(cible)):
            return
        commande = erplibre_target.bloc_reprise(
            cible,
            cible_make=self.ERPLIBRE_ODOO_TARGET,
            methode=methode,
            exclus=erplibre_target.exclusions(".") if copie else (),
            avis_garde=t(erplibre_target.GARDE_REPRISE),
        )
        print(f"{t('Will execute:')} {commande}")
        if copie:
            self._deploy_non_envoye()
        try:
            frappe = click.prompt(
                t("Type the target path in full to resume the install there:"),
                prompt_suffix=" ",
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if frappe != cible.path:
            print(t("Destination not retyped — nothing was sent."))
            return
        code = self.execute.exec_command_live(
            commande, source_erplibre=False, single_source_erplibre=True
        )
        if code:
            self._deploy_echec(cible, code, reprise=True)
            return
        self._deploy_fini(cible)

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
        """Le verdict du chemin, sondé AVANT toute écriture.

        Rend (verdict, méthode) : `erplibre_target.LIBRE`,
        `erplibre_target.EN_ATTENTE` pour l'arbre d'une pose inachevée, avec
        la méthode que porte son témoin, ou "" après avoir dit pourquoi le
        chemin est refusé. La méthode ne vaut que pour EN_ATTENTE.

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
            en_attente = erplibre_target.pose_en_attente(sortie)
        else:
            etat = erplibre_target.etat_local(cible.path)
            vus = []
            en_attente = erplibre_target.pose_en_attente_locale(cible.path)
        if etat == erplibre_target.LIBRE:
            return erplibre_target.LIBRE, ""
        if etat == erplibre_target.MUET:
            avis = t("The probe said nothing — the path counts as occupied:")
            print(f"⛔ {avis} {erplibre_target.lieu(cible)}")
            return "", ""
        if etat == erplibre_target.ERPLIBRE and en_attente:
            return erplibre_target.EN_ATTENTE, en_attente
        if etat == erplibre_target.ERPLIBRE:
            trace = f" ({', '.join(vus)})" if vus else ""
            print(
                f"⛔ {t('An ERPLibre is already there — nothing was touched:')}"
                f" {erplibre_target.lieu(cible)}{trace}"
            )
            return "", ""
        print(
            f"⛔ {t('Something is already there — nothing was touched:')}"
            f" {erplibre_target.lieu(cible)}"
        )
        return "", ""

    def _deploy_commande(self, cible, methode):
        """Le bloc shell qui posera l'installation.

        La copie vers un hôte distant part d'ICI : rsync pousse l'arbre, puis
        ssh lance l'installation là-bas. Le clone, avec ou sans installation,
        tourne entièrement chez la cible, avec un terminal quand il installe :
        sudo doit pouvoir y demander son mot de passe. Ce que la garde imprime
        avant de renoncer y entre traduit.
        """
        genre, branche = methode
        make = self.ERPLIBRE_ODOO_TARGET
        avis = t(erplibre_target.GARDE)
        if genre in ("clone", "clone_seul"):
            bloc = erplibre_target.bloc_clone(
                cible.path,
                git_url=self.ERPLIBRE_GIT_URL,
                branche=branche,
                cible_make=make if genre == "clone" else None,
                avis_garde=avis,
            )
            if cible.alias:
                return erplibre_target.bloc_distant(
                    cible.alias, bloc, terminal=genre == "clone"
                )
            return bloc
        exclus = erplibre_target.exclusions(".")
        if cible.alias:
            return erplibre_target.bloc_copie(
                cible, cible_make=make, exclus=exclus, avis_garde=avis
            )
        return erplibre_target.bloc_local_copie(
            cible.path, cible_make=make, exclus=exclus, avis_garde=avis
        )

    def _cible_executer(self, cible, bloc, entree="", delai=120):
        """(code, sortie, erreur) d'un bloc exécuté chez la cible.

        Une cible locale passe par `bash -c`, un alias par ssh : le même
        bloc, et la seule différence est l'enveloppe. La charge éventuelle
        arrive sur l'ENTRÉE STANDARD et jamais dans un argument, qui se lit
        dans un journal comme dans la table des processus.

        `BatchMode` refuse toute question : un hôte qui demanderait un mot de
        passe bloquerait le menu sur une invite que personne ne voit venir.
        La commande part en UN SEUL argument, « sh -c '<bloc>' », que
        l'interpréteur de connexion de là-bas relit une fois : c'est `sh` qui
        lit le bloc, même chez un compte dont le shell est fish ou tcsh.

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
                erplibre_target.commande_sh(bloc),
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
