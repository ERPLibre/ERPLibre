#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'adaptateur d'Aider : les lignes de commande qu'on lui passe, et son
historique. PUR, sauf `historique` qui lit un fichier et
`question_en_fichier` qui en écrit un, temporaire.

Aider n'a pas de répertoire de séances : il écrit son historique dans le
dépôt où on le lance, en `.aider.chat.history.md`. Lancé ici, c'est la
racine du dépôt ERPLibre, que `.gitignore` tient hors de l'index.

Quatre options valent pour tout lancement :

- `--no-auto-commits` : Aider commiterait chaque modification sous son
  propre message, qui ne suit pas la convention de ce dépôt. Le commit
  reste à l'opérateur.
- `--git-commit-verify` : un `/commit` tapé dans Aider passe par les hooks
  du dépôt. Sans elle, Aider commite en `--no-verify -a`, ce qui saute le
  refus d'un commit sur master et le contrôle du message.
- `--no-check-update` et `--no-analytics` : aucune requête vers l'amont
  qui ne soit pas demandée, et aucune question d'adhésion au démarrage.
"""

import contextlib
import os
import tempfile

HISTORIQUE = ".aider.chat.history.md"

COMMUNES = (
    "--no-auto-commits",
    "--git-commit-verify",
    "--no-check-update",
    "--no-analytics",
)

# La clé posée quand le serveur n'en exige aucune. Aider passe par LiteLLM,
# qui refuse un fournisseur `openai/` sans clé : une valeur quelconque
# suffit, et elle REMPLACE une vraie clé, qui n'a pas à partir vers un
# serveur local.
CLE_VIDE = "sans-cle"


def branchement(base: str, modele: str, cle: str = "") -> tuple[list, dict]:
    """(arguments, environnement) qui pointent Aider sur un serveur OpenAI.

    `base` est la racine d'API, `/v1` compris ; `modele` le nom que le
    serveur annonce, préfixé `openai/` pour que LiteLLM le route vers
    `base` au lieu de le chercher chez un fournisseur. La clé passe par
    l'environnement, jamais par argv, que /proc expose à tout compte.

    Elle est posée deux fois. Aider charge `~/.env` et le `.env` du dépôt
    APRÈS son démarrage, en écrasant `OPENAI_API_KEY` : seule, la clé posée
    ici céderait à une vraie clé écrite là. `AIDER_OPENAI_API_KEY` est son
    option `--openai-api-key`, qu'il recopie dans `OPENAI_API_KEY` après ce
    chargement, et qui l'emporte donc.
    """
    arguments = [
        "--openai-api-base",
        base,
        "--model",
        f"openai/{modele}",
        "--no-show-model-warnings",
    ]
    cle = cle or CLE_VIDE
    return arguments, {"OPENAI_API_KEY": cle, "AIDER_OPENAI_API_KEY": cle}


def argv_lancer(binaire: str, branche=()) -> list[str]:
    """Aider interactif, sur `branche` s'il y en a une."""
    return [binaire, *COMMUNES, *branche]


def argv_question(binaire: str, fichier_question: str, branche=()) -> list[str]:
    """Une question, une réponse, puis Aider rend la main.

    Le mode `ask` répond sans modifier aucun fichier : c'est ce qui en fait
    une question et non une consigne. L'historique de la séance précédente
    n'est pas rechargé, si bien que la réponse ne dépend que de la question.

    La question arrive par `--message-file`, jamais en argument : une ligne
    de commande se lit dans /proc par tout compte de la machine tant
    qu'Aider tourne. `fichier_question` est le chemin que rend
    `question_en_fichier`.
    """
    return [
        binaire,
        *COMMUNES,
        *branche,
        "--chat-mode",
        "ask",
        "--no-restore-chat-history",
        "--message-file",
        fichier_question,
    ]


@contextlib.contextmanager
def question_en_fichier(question: str, *, dossier=None):
    """Le chemin d'un fichier qui porte `question`, retiré à la sortie.

    `mkstemp` crée le fichier en 0600 et sous un nom imprévisible : seul le
    compte qui lance Aider le lit, et aucun autre ne peut le préparer à
    l'avance. Le fichier part à la sortie du bloc, qu'Aider ait réussi,
    échoué ou été interrompu.
    """
    descripteur, chemin = tempfile.mkstemp(
        prefix="aider-question-", suffix=".txt", dir=dossier
    )
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
            fichier.write(question)
        yield chemin
    finally:
        with contextlib.suppress(OSError):
            os.unlink(chemin)


def historique(repertoire: str, *, lignes: int = 40):
    """(chemin, taille en octets, dernières lignes) de l'historique, ou None.

    Rend None quand le fichier manque : Aider n'a jamais été lancé dans ce
    dépôt. Un fichier illisible rend aussi None plutôt que de lever.
    """
    chemin = os.path.join(repertoire, HISTORIQUE)
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            contenu = fichier.read()
    except OSError:
        return None
    return chemin, len(contenu.encode()), contenu.splitlines()[-lignes:]
