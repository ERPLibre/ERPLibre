#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import os
import sys
import time

new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)

from selenium.common.exceptions import (
    StaleElementReferenceException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from script.selenium import selenium_lib

# Secondes laissées à la connexion pour aboutir ou être refusée. La première
# ouverture de /odoo après un démarrage d'Odoo assemble les bundles d'assets,
# et la page de connexion reste affichée tout ce temps.
DELAI_CONNEXION = 60

# L'alerte qu'Odoo affiche dans le formulaire quand il refuse l'identifiant
# ou le mot de passe.
ALERTE_REFUS = ".oe_login_form .alert-danger"


def fill_parser(parser):
    group_login = parser.add_argument_group(title="Login")
    group_login.add_argument(
        "--open_dashboard",
        action="store_true",
        help="Open application Board.",
    )
    group_login.add_argument(
        "--default_email_auth",
        default="admin",
        help="Email to use to authenticate with admin.",
    )
    group_login.add_argument(
        "--default_password_auth",
        default="admin",
        help=(
            "Password to use to authenticate with admin. Prefer"
            " --default_password_auth_env: a value given here travels"
            " through argv, which every user on the machine can read."
        ),
    )
    group_login.add_argument(
        "--default_password_auth_env",
        default=None,
        help=(
            "NAME of an environment variable holding the password. Only"
            " the name reaches the command line; the value never does."
        ),
    )


def attendre_issue_connexion(driver, page_avant, delai=DELAI_CONNEXION, pas=0.5):
    """Attend l'issue d'un envoi du formulaire de connexion.

    Rend True quand l'URL a quitté /web/login, False quand une NOUVELLE page
    de connexion porte l'alerte de refus. `page_avant` est l'élément html de
    la page d'avant l'envoi : tant qu'il n'est pas périmé, l'alerte visible
    peut être celle d'un refus précédent, et ne compte pas. Ni l'un ni
    l'autre au bout de `delai` secondes lève TimeoutException : un serveur
    lent n'est pas un refus.
    """

    def issue(drv):
        if "/web/login" not in drv.current_url:
            return "connecte"
        try:
            page_avant.tag_name
            return False
        except StaleElementReferenceException:
            pass
        if drv.find_elements(By.CSS_SELECTOR, ALERTE_REFUS):
            return "refuse"
        return False

    # Une page en cours de chargement fait lever le pilote : on réessaie.
    attente = WebDriverWait(
        driver,
        delai,
        poll_frequency=pas,
        ignored_exceptions=(WebDriverException,),
    )
    resultat = attente.until(
        issue,
        message=f"connexion sans réponse au bout de {delai} s",
    )
    return resultat == "connecte"


def run(
    config,
    selenium_tool,
    default_email_auth=None,
    default_password_auth=None,
    no_try_test=False,
):
    """Connecte le navigateur depuis la page /web/login ouverte.

    Rend True une fois connecté, False si Odoo refuse les identifiants. Un
    refus est retenté une fois avec test/test, sauf `no_try_test`. Lève
    TimeoutException quand la connexion n'aboutit ni n'échoue dans le
    délai, voir attendre_issue_connexion.
    """
    # Trouvez les éléments du formulaire
    courriel_input = selenium_tool.get_element(by=By.NAME, value="login")
    mot_de_passe_input = selenium_tool.get_element(by=By.NAME, value="password")
    # div_connexion_button = selenium_tool.get_element(by=By.CLASS_NAME, value="oe_login_buttons")
    connexion_button = selenium_tool.get_element(
        by=By.CSS_SELECTOR, value="[type='submit']"
    )

    # try:
    #     connexion_button = selenium_tool.driver.find_element(
    #         By.XPATH,
    #         "/html/body/div/div/div/form/div[3]/button",
    #         # '//button[contains(text(), "Log in")]'
    #     )
    # except Exception:
    #     connexion_button = selenium_tool.driver.find_element(
    #         By.XPATH,
    #         "/html/body/div/main/div/form/div[3]/button",
    #         # '//button[contains(text(), "Connexion")]'
    #     )

    # Remplissez le courriel et le mot de passe
    email_auth = default_email_auth if default_email_auth else config.default_email_auth
    # L'environnement l'emporte : /proc/<pid>/cmdline est lisible par tout
    # utilisateur de la machine, /proc/<pid>/environ par son seul
    # propriétaire. Le nom de la variable, lui, n'est pas un secret.
    pass_env = getattr(config, "default_password_auth_env", None)
    pass_auth = (
        (pass_env and os.environ.get(pass_env))
        or default_password_auth
        or config.default_password_auth
    )
    courriel_input.clear()
    mot_de_passe_input.clear()
    courriel_input.send_keys(email_auth)
    mot_de_passe_input.send_keys(pass_auth)

    # La page d'avant l'envoi, pour reconnaître la page qui lui succède.
    page_avant = selenium_tool.driver.find_element(By.TAG_NAME, "html")

    # Cliquez sur le bouton "Connexion"
    try:
        connexion_button.click()
    except Exception as e:
        if 'class="modal o_technical_modal show modal_shown"> obscures it' in str(e):
            # Click it
            # xpath_button = "//div[hasclass('o_technical_modal')]/div/div/footer/button"
            xpath_button = (
                "//div[contains(@class, 'o_technical_modal')]/div/div/footer/button"
            )
            error_button = selenium_tool.driver.find_element(By.XPATH, xpath_button)
            error_button.click()

            # Les valeurs RÉSOLUES, pas celles du config : la reprise
            # renvoyait le défaut « admin » dès qu'un identifiant avait été
            # fourni autrement, et échouait sans dire pourquoi.
            courriel_input.send_keys(email_auth)
            mot_de_passe_input.send_keys(pass_auth)

            connexion_button.click()
        else:
            raise e

    # Attendez que l'élément soit cliquable
    # wait = WebDriverWait(selenium_tool.driver, 5)
    # menu_toggle = wait.until(
    #     EC.element_to_be_clickable((By.XPATH, "/html/body/header/nav/ul[1]/li/a"))
    # )
    #
    # # Cliquez sur l'élément
    # menu_toggle.click()
    #
    # # Attendez que le lien soit cliquable
    # menu_item = wait.until(
    #     EC.element_to_be_clickable(
    #         (
    #             By.XPATH,
    #             "/html/body/header/nav/ul[1]/li/div/a[2]",
    #         )
    #     )
    # )

    if not attendre_issue_connexion(selenium_tool.driver, page_avant):
        if no_try_test:
            print(f"Connexion refusée pour « {email_auth} ».")
            return False
        return run(
            config,
            selenium_tool,
            default_email_auth="test",
            default_password_auth="test",
            no_try_test=True,
        )

    # Remove chatbot if open, because will crash wizard div[4] (to div[5])
    selenium_tool.check_bot_chat_and_close()

    # Open View
    if config.open_dashboard:
        selenium_tool.odoo_website_menu_click("Tableaux de bord")

    # Open conversation chat
    # conversation_button = selenium_tool.driver.find_element(By.XPATH, '/html/body/header/nav/ul[3]/li[2]/a')
    # conversation_button.click()

    # Close bot chat
    # conversation_button = selenium_tool.driver.find_element(By.XPATH, '/html/body/div[3]/div[1]/span[2]/a[2]')
    # conversation_button.click()

    # Fermez le navigateur
    # selenium_tool.driver.quit()

    # Force use dark mode if enable
    time.sleep(1)
    selenium_tool.odoo_profile_click(
        enable_dark_mode=not config.no_dark_mode, enable_tour=False
    )

    print("End web_login.py")
    return True


def stdin_est_un_terminal():
    """Rend True si l'entrée standard est un terminal.

    Une entrée absente (None) ou déjà fermée n'en est pas un.
    """
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def fenetre_ouverte(driver):
    """Rend True tant que le navigateur garde au moins une fenêtre.

    Une session close par la fermeture de sa dernière fenêtre fait lever le
    pilote, ou rend son service injoignable : les deux valent fenêtre
    fermée.
    """
    try:
        return bool(driver.window_handles)
    except Exception:
        return False


def garder_ouvert(driver, headless=False, pas=1.0):
    """Garde le navigateur ouvert jusqu'à ce que l'utilisateur en ait fini.

    Avec un terminal sur l'entrée standard, attend Entrée. Sans terminal —
    lancé par un autre programme, l'entrée est un tube ou /dev/null —
    input() bloquerait sur le tube, ou lèverait EOFError et fermerait le
    navigateur aussitôt : le pilote est plutôt interrogé toutes les `pas`
    secondes jusqu'à la fermeture de la dernière fenêtre. `headless` n'a
    pas de fenêtre à fermer et n'attend pas. Ctrl+C et une fin d'entrée
    terminent l'attente sans trace d'appel. Le pilote est ensuite quitté.
    """
    try:
        if stdin_est_un_terminal():
            input("Appuie sur Entrée pour fermer...")
        elif not headless:
            print("Ferme la fenêtre du navigateur pour terminer.")
            while fenetre_ouverte(driver):
                time.sleep(pas)
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        try:
            driver.quit()
        except Exception:
            pass


def compute_args(args):
    pass


def main():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""Selenium script to open web browser to ERPLibre.""",
        epilog="""\
    """,
    )
    # Generate parser
    selenium_lib.fill_parser(parser)
    fill_parser(parser)
    args = parser.parse_args()
    # De la couche la plus BASSE à la sienne : sauter la base laissait la
    # réconciliation des pilotes sans effet.
    selenium_lib.compute_args(args)
    compute_args(args)
    # Instance selenium tool
    selenium_tool = selenium_lib.SeleniumLib(args)
    selenium_tool.configure()
    selenium_tool.start_record()
    # Execute
    run(args, selenium_tool)
    selenium_tool.stop_record()
    garder_ouvert(selenium_tool.driver, headless=args.headless)
    return 0


if __name__ == "__main__":
    sys.exit(main())
