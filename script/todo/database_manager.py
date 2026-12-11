#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import datetime
import getpass
import logging
import os
import shlex

from script.database import (
    backup_ship,
    backup_verify,
    backup_witness,
    drill_guard,
)
from script.remote import appliance_ssh, deploy_target
from script.todo.todo_i18n import t

_logger = logging.getLogger(__name__)


def _oui(reponse):
    """« Défaut non » : seule une réponse explicite accepte, FR ou EN."""
    return reponse.strip().lower() in ("y", "yes", "o", "oui")


def _non(reponse):
    """« Défaut oui » : seule une réponse explicite refuse, FR ou EN.

    « non » compte : comparer à « n » seul ferait de « non » un oui.
    """
    return reponse.strip().lower() in ("n", "no", "non")


try:
    import click

    from script.todo import todo_file_browser
except Exception:
    click = None
    todo_file_browser = None


class DatabaseManager:
    def __init__(self, execute, fill_help_info) -> None:
        self._execute = execute
        self._fill_help_info = fill_help_info
        self._dir_path: str | None = None

    def _on_dir_selected(self, path: str) -> None:
        self._dir_path = path

    def _list_databases(self) -> tuple[bool, list]:
        """(a-t-on pu lire, les bases). DEUX réponses, jamais confondues.

        Zéro base EST une réponse ; une liste illisible n'en est pas une.
        Les rendre par une seule valeur fausse laisse un appelant qui
        détruit conclure « il n'y a rien à écraser » d'un PostgreSQL muet.

        Le code de retour est vérifié : la sortie et l'erreur sont fusionnées
        dans le même flux (`stderr=STDOUT`, execute.py), donc sans lui les
        lignes d'une trace d'appel deviennent des noms de base.
        """
        status, output = self._execute.exec_command_live(
            "./odoo_bin.sh db list",
            return_status_and_output=True,
            quiet=True,
            source_erplibre=False,
            single_source_erplibre=True,
        )
        if status:
            print(
                f"\u274c {t('Cannot list the databases (exit code): ')}"
                f"{status}"
            )
            print(f"   {t('Is PostgreSQL running?')}")
            for line in output[-5:]:
                print(f"   {line}")
            return False, []
        return True, [a.strip() for a in output if a.strip()]

    def _may_destroy(self, database_name: str) -> bool:
        """Le feu vert avant d'écraser une base. Faux arrête tout.

        LE POINT DE PASSAGE de l'étage interactif. Restaurer DÉTRUIT la
        base cible, dont le nom est du texte libre : la collision était
        imprimée et jamais questionnée.

        Trois réponses, et la troisième est la seule qui demande quelque
        chose. Une base absente n'a rien à protéger. Une base d'exercice —
        drapeau de neutralisation ou compte d'essai — passe, et la ligne
        le DIT : muette, elle ne distingue plus une base reconnue d'une
        base que rien n'a lue. Tout le reste fait retaper le nom, parce que
        recopier oblige à regarder ce qu'on détruit là où « o » se tape par
        réflexe.

        L'étage LOT n'en veut pas : une base fraîchement restaurée n'a ni
        drapeau ni compte d'essai, donc elle se lit réelle, et la garde y
        refuserait les dizaines de cibles make qui recyclent leurs noms.
        """
        lisible, bases = self._list_databases()
        if not lisible:
            # Ne pas savoir n'est pas savoir qu'il n'y a rien.
            print(f"\u274c {t('Nothing is destroyed without reading first.')}")
            return False
        if database_name not in bases:
            return True
        if drill_guard.is_drill_database(database_name):
            print(
                f"\u2139\ufe0f  {t('Drill database: destroying it is safe.')}"
            )
            return True
        print(
            f"\u26a0\ufe0f  {t('This database will be ERASED: ')}"
            f"{database_name}"
        )
        retape = input(
            f"\U0001f4ac {t('Retype its name to confirm: ')}"
        ).strip()
        if retape != database_name:
            print(t("Database deletion cancelled."))
            return False
        return True

    def select_database(self) -> str | bool:
        """Faire choisir UNE base parmi celles que PostgreSQL expose."""
        lisible, databases = self._list_databases()
        if not lisible:
            return False
        if not databases:
            print(f"ℹ️  {t('No database on this PostgreSQL server.')}")
            return False

        choices = [{"prompt_description": a} for a in databases]
        help_info = self._fill_help_info(choices)
        valid_choices = [str(a + 1) for a in range(len(databases))]

        while True:
            answer = click.prompt(help_info)
            print()
            if answer == "0":
                return False
            elif answer in valid_choices:
                database_name = databases[int(answer) - 1]
                print(database_name)
                return database_name
            else:
                print(t("Command not found !"))

    def select_databases(self) -> list:
        """Faire choisir UNE OU PLUSIEURS bases, par leurs numéros.

        Les numéros se séparent par des espaces (une virgule est tolérée).
        Rend les noms dans l'ordre tapé, sans doublon, ou une liste vide pour
        « 0 ». Une réponse qui contient un seul numéro invalide est refusée
        en entier et redemandée : effacer « ce qui était valide » d'une
        saisie fautive détruirait une base que l'on n'a peut-être pas visée.
        """
        lisible, databases = self._list_databases()
        if not lisible:
            return []
        if not databases:
            print(f"ℹ️  {t('No database on this PostgreSQL server.')}")
            return []

        choices = [{"prompt_description": a} for a in databases]
        help_info = (
            self._fill_help_info(choices)
            + t("Numbers separated by spaces, e.g. 1 3 4")
            + "\n"
        )
        valid_choices = {str(a + 1) for a in range(len(databases))}

        while True:
            answer = click.prompt(help_info)
            print()
            numbers = answer.replace(",", " ").split()
            if numbers == ["0"]:
                return []
            invalid = [n for n in numbers if n not in valid_choices]
            if not numbers or invalid:
                print(f"{t('Invalid choice:')} {' '.join(invalid or [answer])}")
                continue
            selected = []
            for number in numbers:
                name = databases[int(number) - 1]
                if name not in selected:
                    selected.append(name)
            return selected

    def _confirm_drop(self, message: str) -> bool:
        """Ask for an explicit 'oui'/'yes' confirmation, default is no."""
        print(f"⚠️  {message}")
        answer = input(t("Type 'oui' to confirm (default: no): ")).strip().lower()
        return answer in ("oui", "yes")

    def drop_database(self) -> None:
        print(f"⚠️  {t('Erase databases — irreversible operation!')}")
        choices = [
            {"prompt_description": t("Erase ALL databases (make db_drop_all)")},
            {"prompt_description": t("Erase one or more databases")},
        ]
        help_info = self._fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return
            elif status == "1":
                self._drop_all_databases()
                return
            elif status == "2":
                self._drop_selected_databases()
                return
            else:
                print(t("Command not found !"))

    def _drop_all_databases(self) -> None:
        if not self._confirm_drop(
            t("You are about to erase ALL databases. This cannot be undone.")
        ):
            print(t("Database deletion cancelled."))
            return
        self._execute.exec_command_live(
            "make db_drop_all",
            source_erplibre=False,
            single_source_erplibre=True,
        )

    def _drop_selected_databases(self) -> None:
        """Effacer les bases choisies, après UNE confirmation qui les nomme.

        Toutes sont nommées avant la question : on confirme ce qu'on lit.
        Un échec n'arrête pas les suivantes — chaque base est indépendante —
        et le bilan dit lesquelles restent.
        """
        names = self.select_databases()
        if not names:
            print(t("No database selected."))
            return
        if len(names) == 1:
            message = t(
                "You are about to erase the database '{database}'."
                " This cannot be undone."
            ).format(database=names[0])
        else:
            message = t(
                "You are about to erase {count} databases. This cannot be undone:"
            ).format(count=len(names))
            message += "".join(f"\n   - {name}" for name in names)
        if not self._confirm_drop(message):
            print(t("Database deletion cancelled."))
            return
        # LA MÊME PORTE QUE LA RESTAURATION, et pour la même raison : un
        # « oui » se tape par réflexe, recopier un nom oblige à regarder.
        # Une base d'exercice passe sans question ; une autre fait retaper
        # son nom, une par une.
        #
        # Sans elle, l'étage LOT serait plus sûr que l'unité, ce qui est à
        # rebours : « db_drop_all » consulte le garde d'exercice et REFUSE
        # ce qui ne se prouve pas jetable.
        refused = [name for name in names if not self._may_destroy(name)]
        failed = list(refused)
        for name in names:
            if name in refused:
                continue
            status, _output = self._execute.exec_command_live(
                f"./odoo_bin.sh db drop {name}",
                return_status_and_output=True,
                source_erplibre=False,
                single_source_erplibre=True,
            )
            if status:
                failed.append(name)
        erased = [name for name in names if name not in failed]
        if erased:
            print(f"✅ {t('Erased:')} {', '.join(erased)}")
        if failed:
            print(f"❌ {t('Not erased:')} {', '.join(failed)}")

    def restore_from_database(self, show_remote_list: bool = True) -> None:
        """Restaurer une sauvegarde : un nom d'image_db/, un chemin, ou le
        parcours. Un chemin désigne une sauvegarde gardée HORS du checkout,
        la place d'une base de client : image_db/ est le clone d'un dépôt
        public, et db_restore.py ne garde jamais de cache d'un chemin."""
        path_image_db = os.path.join(os.getcwd(), "image_db")
        print(f"[1] {t('By file name, from image_db')}")
        print(f"[2] {t('By path, a backup kept outside the checkout (no cache)')}")
        print(f"[] {t('Browse image_db')} {path_image_db}")
        status = input(f"\U0001f4ac {t('Select: ')}")
        if status == "1":
            file_name = self._ask_image_db_file_name(path_image_db)
        elif status == "2":
            file_name = self._ask_backup_path()
        else:
            file_name = self.open_file_image_db()
        if not file_name:
            print(t("No backup selected, nothing restored."))
            return

        default_database_name = os.path.basename(file_name).replace(" ", "_")
        if default_database_name.endswith(".zip"):
            default_database_name = default_database_name[:-4]

        database_name = input(
            f"\U0001f4ac {t('Database name (default=')}{default_database_name}) : "
        )
        if not database_name:
            database_name = default_database_name

        cible, commandes = self._restore_commands(file_name, database_name)
        # APRÈS les questions, qui peuvent encore renommer la cible
        # (« _neutralize »), et AVANT la première commande : restaurer
        # DÉTRUIT la base cible, dont le nom est du texte libre.
        if not self._may_destroy(cible):
            return
        for commande in commandes:
            status, _output_lines = self._execute.exec_command_live(
                commande,
                return_status_and_output=True,
                single_source_erplibre=True,
                source_erplibre=False,
            )
            if status:
                # Chaque étape suppose la précédente faite : mettre à jour
                # ou neutraliser une base mal restaurée ne fait qu'empiler
                # une seconde erreur sur la première.
                print(f"❌ {t('Step failed, the next ones are skipped:')}")
                print(f"   {commande}")
                return

    @staticmethod
    def _ask_image_db_file_name(path_image_db):
        """Une sauvegarde de `path_image_db` par son nom ; "" pour renoncer.

        db_restore.py lit « --image » dans image_db/, avec ou sans « .zip » :
        le nom rendu est celui du fichier, tel que le dossier le porte. Un
        nom absent est redemandé, avant toute question sur la base.
        """
        while True:
            nom = input(
                "\U0001f4ac " + t("Backup file name in image_db (empty to cancel): ")
            ).strip()
            if not nom:
                return ""
            for candidat in (nom, f"{nom}.zip"):
                if os.path.isfile(os.path.join(path_image_db, candidat)):
                    return candidat
            print(f"❌ {t('No such file in image_db:')} {nom}")

    @staticmethod
    def _ask_backup_path():
        """Le chemin absolu d'une sauvegarde, tapé ; "" pour renoncer. Un
        fichier absent est redemandé, avant toute question sur la base.
        Absolu, il porte un « / » : db_restore.py le lit tel quel et ne le
        cherche pas dans image_db/."""
        while True:
            reponse = input(
                "\U0001f4ac " + t("Path to the backup .zip (empty to cancel): ")
            ).strip()
            if not reponse:
                return ""
            chemin = os.path.abspath(os.path.expanduser(reponse))
            if os.path.isfile(chemin):
                return chemin
            print(f"❌ {t('No such file: ')}{chemin}")

    def _restore_commands(self, file_name, database_name):
        """Poser toutes les questions, puis rendre (la base cible, les
        commandes dans l'ordre).

        Les questions viennent AVANT la première commande : la restauration
        et les mises à jour durent, et l'on peut s'éloigner une fois la
        dernière réponse donnée.

        La neutralisation a deux temps, comme dans todo_upgrade.py. Odoo
        neutralise pendant le chargement (« --neutralize » de db_restore) ;
        update_prod_to_dev.sh installe ensuite les modules de
        développement (compte test/test, courriel et sauvegardes coupés).
        La mise à jour « avant » se place entre les deux : ces modules
        s'installent alors sur des modules déjà au niveau du code.

        « --neutralize » n'est passé qu'à partir d'Odoo 16 : avant,
        `odoo_db_legacy.py` refuse l'option et la restauration échoue dès
        la première commande. update_prod_to_dev.sh reste alors le seul
        temps de la neutralisation, et le suffixe « _neutralize » est gardé.

        Un chemin (« / » dans `file_name`) n'a jamais de cache
        (db_restore.nom_cache) : la question du cache n'est pas posée.

        Les deux noms sont CITÉS : ils traversent une commande exécutée par
        bash, où un point-virgule tapé au clavier ouvre une commande.
        """
        from script.database import db_duplicate

        cache = "/" not in file_name and _oui(
            input(
                "\U0001f4ac "
                + t(
                    "Keep a _cache_ copy, not neutralized, to speed up the"
                    " next restore of this image (y/N, default: N)? "
                )
            )
        )
        neutraliser = not _non(
            input("\U0001f4ac " + t("Neutralize the database (Y/n, default: Y)? "))
        )
        if neutraliser:
            avant = _oui(
                input(
                    "\U0001f4ac "
                    + t("Update all addons before neutralizing (y/N, default: N)? ")
                )
            )
            apres = _oui(
                input(
                    "\U0001f4ac "
                    + t("Update all addons after neutralizing (y/N, default: N)? ")
                )
            )
            database_name += "_neutralize"
        else:
            avant = False
            apres = _oui(
                input("\U0001f4ac " + t("Update all addons (y/N, default: N)? "))
            )

        base = shlex.quote(database_name)
        restore = f"python3 ./script/database/db_restore.py -d {base} "
        if neutraliser and db_duplicate.supporte_neutralisation():
            restore += "--neutralize "
        if not cache:
            restore += "--ignore_cache "
        restore += f"--image {shlex.quote(file_name)}"
        update_all = f"./script/addons/update_addons_all.sh {base}"

        commandes = [restore]
        if avant:
            commandes.append(update_all)
        if neutraliser:
            commandes.append(f"./script/addons/update_prod_to_dev.sh {base}")
        if apres:
            commandes.append(update_all)
        return database_name, commandes

    def duplicate_database(self) -> None:
        """Copier une base, et proposer de la neutraliser.

        On passe par `db_duplicate.py`, donc par Odoo, et non par un
        `CREATE DATABASE … TEMPLATE` : lui seul coupe les connexions
        ouvertes sur la source, régénère le `database.uuid`, copie le
        filestore et sait neutraliser pour de bon.

        La neutralisation est proposée par DÉFAUT. Une copie non
        neutralisée d'une base de production garde ses crons actifs, se
        replie sur le `smtp_server` de la configuration quand elle n'a
        aucun serveur de courriel, et garde ses clés de paiement vivantes.
        Le défaut à « oui » est le seul qui protège celui qui appuie sur
        Entrée.
        """
        source = self.select_database()
        if not source:
            return
        # LA NEUTRALISATION SE DEMANDE D'ABORD, parce qu'elle décide de ce
        # que le nom a le droit d'annoncer. Posée après, elle laissait
        # « <source>_neutralize » comme défaut à qui allait la décliner :
        # taper Entrée puis « n » rendait une base au nom rassurant qui
        # garde ses tâches planifiées, son repli SMTP et ses clés de
        # paiement vivantes.
        reponse = (
            input(f"\U0001f4ac {t('Neutralize the copy (Y/n)? ')}").strip().lower()
        )
        neutraliser = reponse != "n"
        if not neutraliser:
            print(
                f"⚠️  {t('The copy will keep its scheduled actions, its')}"
                f" {t('outgoing mail and its payment providers.')}"
            )
        defaut = f"{source}_neutralize" if neutraliser else f"{source}_copy"
        cible = input(
            f"\U0001f4ac {t('Name of the copy (default=')}{defaut}) : "
        ).strip()
        cible = cible or defaut
        # UN NOM CHOISI À LA MAIN N'EST PAS REFUSÉ, mais s'il annonce une
        # neutralisation qui n'a pas lieu, le taire laisse la base mentir à
        # qui la relira dans six mois — et le nom ne trompe pas que l'œil :
        # le test de fumée en tirait son verdict avant de s'authentifier.
        if not neutraliser and "neutralize" in cible.lower():
            print(f"⚠️  {t('This name says neutralized, and it is not.')}")

        commande = f"python3 ./script/database/db_duplicate.py -s {source} -d {cible}"
        if neutraliser:
            commande += " --neutralize"
        status, _ = self._execute.exec_command_live(
            commande,
            return_status_and_output=True,
            single_source_erplibre=True,
            source_erplibre=False,
        )
        if status:
            print(f"❌ {t('The duplication failed.')}")
            return
        # RELIRE plutôt que croire : c'est le contrôle qui manquait aux
        # trois modules maison, dont aucun ne posait le drapeau.
        if neutraliser:
            self._report_neutralize(cible)

    @staticmethod
    def _report_neutralize(database: str) -> None:
        """Dire ce que la neutralisation a réellement pris."""
        try:
            from script.analyse import monitoring

            print()
            print(
                monitoring.neutralize_report(
                    monitoring.neutralize_state(database), colour=True
                )
            )
        except Exception as exc:  # noqa: BLE001 - un rapport, pas le sujet
            print(f"ℹ️  {t('Cannot read the copy back: ')}{exc}")

    @staticmethod
    def _guard_image_db():
        """Rendre non committable ce que la sauvegarde va écrire dans
        image_db/, clone d'un dépôt public (image_db_guard.py)."""
        from script.database import image_db_guard

        image_db_guard.proteger(os.getcwd())

    # Le répertoire des images du dépôt. Nommé ici parce que deux
    # méthodes le cherchent, et qu'une seconde composition diverge le jour
    # où il change de nom.
    IMAGE_DIR = "image_db"

    @classmethod
    def backup_archive(cls, backup_name, exists=os.path.isfile) -> str:
        """Le chemin de l'archive produite, ou "" si on ne la trouve pas.

        "" NE VEUT PAS DIRE « absente », et les confondre ferait annoncer
        une sauvegarde manquante là où elle est peut-être parfaite. Le nom
        est résolu par `odoo-bin`, dont le code ne vit pas dans ce dépôt :
        ne pas trouver le fichier dit qu'on ne sait pas où il est.

        DEUX FORMES SONT CHERCHÉES parce que deux ont cours : l'option
        `--restore_image` est documentée « nom sans .zip », et l'écran
        propose un nom qui porte déjà le sien. Chercher les deux vaut
        mieux que parier sur celle qui a résolu.

        `exists` est injectable : la décision se vérifie sans poser un
        fichier sur le disque.
        """
        for candidat in (backup_name, f"{backup_name}.zip"):
            chemin = os.path.join(cls.IMAGE_DIR, candidat)
            if exists(chemin):
                return chemin
        return ""

    @staticmethod
    def verify_and_witness(path: str, label: str = ""):
        """Relit la sauvegarde, DIT jusqu'où, et fait survivre le constat.

        Un vérificateur ne dit que ce qu'il voit à l'instant où on le
        lance, et personne ne le relance avant d'en avoir besoin. Le
        témoin est ce qui permet de répondre « la dernière fois qu'on a
        regardé, c'était il y a trois semaines » — une réponse que ni le
        fichier ni le vérificateur ne portent.

        Le constat est un PLUS : ne pas pouvoir l'écrire ne doit pas
        emporter une sauvegarde qui, elle, est faite. D'où le refus
        DIT plutôt que levé.
        """
        if not path:
            print(
                "ℹ️  "
                f"{t('Archive not found where expected; not verified: ')}"
                f"{label}"
            )
            return None
        constat = backup_verify.verify(path)
        if constat.verdict == backup_verify.SOUND:
            _logger.info(f"'{path}' : {', '.join(constat.checks)}.")
        else:
            _logger.error(
                f"'{path}' : {constat.verdict}"
                f" ({', '.join(constat.checks) or t('nothing checked')})."
            )
        try:
            backup_witness.record(constat)
        except Exception as souci:  # noqa: BLE001 - un constat, pas le sujet
            print(f"ℹ️  {t('Finding not recorded: ')}{souci}")
        return constat

    def _backup_ship(self, constat, path, name) -> None:
        """Dépose la sauvegarde chez la cible, ou DIT qu'il n'y en a pas.

        LE CROCHET ÉTAIT PLANTÉ, ET VIDE. « backup-target » est dans le
        socle des destinations de sortie, avec son port et sa raison — « la
        cible des sauvegardes, l'ouvrir en sortie est ce qui permet de
        sauvegarder sans monter le disque de la machine sur l'hôte » — et
        rien ne le remplissait : le pare-feu d'une machine confinée ouvrait
        cette porte sur le vide.

        Une archive qui n'a pas passé les contrôles ICI ne part pas : en
        déposer ailleurs une qu'on sait abîmée remplirait la cible de
        copies inutilisables, et ferait croire à une sauvegarde.
        """
        if not constat or constat.verdict != backup_verify.SOUND:
            return
        cibles = [
            cible
            for cible in deploy_target.load_all()
            if cible.get("kind") == deploy_target.KIND_BACKUP
        ]
        if not cibles:
            # UNE FOIS, et en nommant où la créer. Se taire ferait qu'une
            # sauvegarde qui ne part nulle part ne se distingue plus d'une
            # sauvegarde qui part.
            print(f"\u2139\ufe0f  {t('No backup target is configured.')}")
            print(f"   {t('Create one in:')} {t('Deployment targets')}")
            return
        cible = deploy_target.with_defaults(cibles[0])
        depot = backup_ship.ship(
            cible,
            deploy_target.fiche(cible),
            path,
            name,
            run=appliance_ssh.run,
        )
        marque = "✅" if depot.verdict == backup_ship.SHIPPED else "⚠️"
        print(f"{marque}  {cible['name']} : {depot.verdict} {depot.detail}")

    def create_backup_from_database(self, show_remote_list: bool = True) -> None:
        self._guard_image_db()
        database_name = self.select_database()
        # Le refus est une réponse : `select_database` rend faux quand
        # PostgreSQL est illisible, qu'aucune base n'existe ou que « 0 »
        # renonce. Sans ce garde, la commande reçoit « --database False », et
        # la question du nom de fichier, posée avant, laisse croire le choix
        # pris.
        if not database_name:
            print(t("No database selected."))
            return
        backup_name = input("\U0001f4ac Backup name (default = name+date.zip) : ")
        if not backup_name:
            backup_name = (
                database_name
                + "_"
                + datetime.datetime.now().strftime("%Y-%m-%d_%Hh%Mm%Ss")
                + ".zip"
            )

        if not backup_name.endswith(".zip"):
            backup_name = backup_name + ".zip"

        print(backup_name)

        cmd = f"./odoo_bin.sh db dump {database_name} --image {backup_name}"
        status, _output_lines = self._execute.exec_command_live(
            cmd,
            return_status_and_output=True,
            single_source_erplibre=True,
            source_erplibre=False,
        )
        # Le code de retour est lu : sans lui, une sauvegarde qui échoue
        # rend le même écran qu'une sauvegarde réussie, et relire une
        # archive qui n'a pas été écrite dirait « absente » pour la
        # mauvaise raison.
        if status:
            print(
                f"❌ {t('The backup command failed; nothing was verified: ')}"
                f"{backup_name}"
            )
            return
        archive = self.backup_archive(backup_name)
        constat = self.verify_and_witness(archive, backup_name)
        # ET AILLEURS. Une sauvegarde qui ne vit que sur la machine qui l'a
        # produite n'en est pas une : le 3-2-1 reste à une copie, un
        # support, zéro hors-site tant que rien ne la déplace.
        self._backup_ship(constat, archive, backup_name)

    def open_file_image_db(self) -> str:
        """Le fichier choisi au parcours, parti d'image_db/ : son nom quand
        il est à la racine d'image_db/, son chemin absolu ailleurs (un
        sous-dossier, ou hors du checkout), "" quand on sort sans choisir."""
        self._dir_path = ""
        path_image_db = os.path.join(os.getcwd(), "image_db")

        file_browser = todo_file_browser.FileBrowser(
            path_image_db, self._on_dir_selected
        )
        file_browser.run_main_frame()
        return self._image_ou_chemin(self._dir_path, path_image_db)

    @staticmethod
    def _image_ou_chemin(chemin, path_image_db):
        if not chemin:
            return ""
        chemin = os.path.abspath(chemin)
        if os.path.dirname(chemin) == os.path.abspath(path_image_db):
            chemin = os.path.basename(chemin)
        print(chemin)
        return chemin

    def select_backup_path(self, start=None) -> str | None:
        """Faire choisir une sauvegarde .zip, au parcours ou au chemin tapé.

        Les deux, parce que ni l'un ni l'autre ne suffit : le parcours part
        d'`image_db/` et n'aide pas si la sauvegarde vient d'ailleurs ; le
        chemin tapé oblige à le connaître. Le parcours d'abord, et une saisie
        directe si l'on en sort sans rien choisir.
        """
        directory = start or os.path.join(os.getcwd(), "image_db")
        if todo_file_browser is not None and os.path.isdir(directory):
            self._dir_path = ""
            browser = todo_file_browser.FileBrowser(directory, self._on_dir_selected)
            browser.run_main_frame()
            if self._dir_path and os.path.isfile(self._dir_path):
                print(self._dir_path)
                return self._dir_path
        answer = input(t("Path to the backup .zip (empty to cancel): ")).strip()
        if not answer:
            return None
        path = os.path.expanduser(answer)
        if not os.path.isfile(path):
            print(f"❌ {t('No such file: ')}{path}")
            return None
        return path

    def download_database_backup_cli(
        self, show_remote_list: bool = True
    ) -> tuple[int, str, str]:
        database_domain = input("Domain Odoo (ex. https://mondomain.com) : ")
        if show_remote_list:
            status, output_lines = self._execute.exec_command_live(
                f"python3 ./script/database/list_remote.py --raw"
                f" --odoo-url {database_domain}",
                return_status_and_output=True,
                single_source_erplibre=True,
                source_erplibre=False,
            )
            if len(output_lines) > 1:
                for index, output in enumerate(output_lines):
                    print(f"{index + 1} - {output}")
                database_name = input("Select id of database :").strip()
            elif len(output_lines) == 1:
                database_name = output_lines[0].strip()
            else:
                database_name = input("Cannot read remote database, Database name :\n")
        else:
            database_name = input("Database name :\n")

        timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%Hh%Mm%Ss")
        default_output_path = f"./image_db/{database_name}_{timestamp}.zip"
        self._guard_image_db()
        output_path = input(f"Output path (default: {default_output_path}) : ").strip()
        if not output_path:
            output_path = default_output_path

        master_password = getpass.getpass(prompt="Master password : ")

        cmd = "script/database/download_remote.sh --quiet"
        my_env = os.environ.copy()
        my_env["MASTER_PWD"] = master_password
        my_env["DATABASE_NAME"] = database_name
        my_env["OUTPUT_FILE_PATH"] = output_path
        my_env["ODOO_URL"] = database_domain
        status, cmd_executed = self._execute.exec_command_live(
            cmd,
            source_erplibre=False,
            return_status_and_command=True,
            new_env=my_env,
        )
        # The script already said why it failed, and wrote no file.
        if status:
            return status, output_path, database_name
        # Relit LE FICHIER QUI VIENT D'ÊTRE ÉCRIT, et non celui du chemin
        # par défaut : sans cela, un autre chemin choisi par l'opérateur
        # fait relire une sauvegarde plus ancienne, ou rien, et annoncer
        # quand même « validée ».
        #
        # Le manifeste ne prouve rien : il manque légitimement aux
        # sauvegardes produites ailleurs, tandis que le dump est la seule
        # pièce indispensable. Le contrôle dit JUSQU'OÙ il est allé, ce qui
        # n'est pas la même chose que « validée ».
        constat = self.verify_and_witness(output_path, output_path)
        if constat is None or constat.verdict != backup_verify.SOUND:
            status = 1
        return status, output_path, database_name
