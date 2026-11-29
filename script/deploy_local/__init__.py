#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Moteur de déploiement local d'ERPLibre : Docker ou git clone, nginx, SSL.

Le paquet ne dépend que de la bibliothèque standard au moment de l'import :
il tourne sur un hôte distant qui n'a pas encore de venv. yaml, pykeepass et
les autres dépendances facultatives s'importent dans la fonction qui s'en
sert, avec un repli ou une erreur `MissingDependency`.

Les modules se répartissent en trois couches :

- la logique pure, qui rend du texte, des argv ou des enregistrements
  (tuning, odoo_conf, compose, nginx_vhost, certificate) ;
- les sondes et appels réseau, toujours injectables (workspace, dockerhub,
  dns_record) ;
- le plan et ses exécuteurs (plan, runner), puis la ligne de commande
  (`python3 -m script.deploy_local`).

Le contrat partagé — erreurs, secrets, ports, faits de l'hôte — vit dans
`common`.
"""

SCHEMA_VERSION = 1
