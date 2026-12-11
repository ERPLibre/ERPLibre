# Conventions de code

Le formatage et le lint sont entièrement décrits par les fichiers de
configuration du dépôt — les lire plutôt que de supposer : `.flake8`,
`.editorconfig` et `.ruff.toml`, qui règle ruff pour l'outillage. Un dépôt
d'addons suit la norme qu'IL déclare, à la version d'outil qu'il fige :
`script/maintenance/format_addon.py --explain <dépôt>` la décrit, et le
profil OCA `conf/ruff.addons.toml` sert à qui n'en déclare aucune.
`make format` applique l'ensemble.

Prettier (via npm) formate XML/JSON/YAML ; `.editorconfig` donne les
indentations par type de fichier.

## Commentaires

Un commentaire dit COMMENT le code fonctionne : ce que la fonction prend, ce
qu'elle rend, l'invariant qu'elle tient, ses effets de bord, la contrainte
technique qu'on ne devine pas en lisant la ligne d'à côté. Il doit se lire
dans dix ans sans rien savoir de la semaine où il a été écrit. La règle vaut
pour les docstrings autant que pour les lignes `#`.

**L'épreuve : le sujet et le temps.** Chaque phrase a le CODE pour sujet, au
présent de ce qu'il fait. Une phrase dont le sujet est un incident, une
machine, une date ou une personne est à couper, où qu'elle se trouve dans le
paragraphe. Le MODE DE DÉFAILLANCE que le code empêche est du fonctionnement
et reste — « une VM renommée se voit attribuer la passerelle ». L'INCIDENT où
on l'a observé est du récit et part — « vécu sur telle VM, annoncée à telle
adresse ».

**Les chiffres.** Une mesure qui établit un fait durable reste, dépouillée de
sa date, de son lieu et de son opérateur : une limite, un seuil, une valeur
que documente l'éditeur. Un relevé de ce qui répondait ce jour-là part.

**Rien d'identifiant, jamais** : nom d'un client ou d'une organisation tierce,
nom de base de données réelle, nom de VM ou d'hôte, adresse IP, courriel,
chemin portant un nom d'utilisateur, libellé ou chiffre tiré des données d'un
client. La seule exception est l'en-tête de copyright : le dépôt nomme son
propriétaire, pas ses clients. Généraliser plutôt que censurer — « sur une
base de production », « sur un hôte qui exige une authentification sudo
interactive » — dit la CLASSE de situation, qui est ce qui sert au lecteur.

**L'exemple qui illustre un interdit s'invente.** La règle a d'abord été
violée par ses propres tests : pour démontrer qu'une adresse et un chemin de
compte sont refusés, ils en portaient de vrais, pris dans le parc. Choisir un
cas réel « parce qu'il est parlant » est exactement le réflexe que la règle
combat, et un test le fige pour toujours. Une valeur inventée démontre aussi
bien ; vérifier qu'elle n'existe nulle part ailleurs dans le dépôt.

Le récit n'est pas perdu, il change de place : l'enquête, les mesures datées
et les impasses vivent dans `tasks/`, qui n'est pas versionné. Ni le fichier
ni le corps du commit ne les portent.

Cela vaut aussi pour l'existant, mais **au fur et à mesure** : on corrige les
commentaires du fichier qu'on touche, au moment où on le touche, et non en une
passe qui réécrirait le dépôt. Le hook `pre-commit` liste ce qui est à relire
dans les fichiers indexés, sans jamais bloquer le commit pour cela ; le même
outil se lance à la main :

```bash
python3 script/analyse/check_comment_hygiene.py script/todo/todo.py
python3 script/analyse/check_comment_hygiene.py --staged
```

🔴 `identifiant` est une trouvaille, à retirer. 🟡 `récit` est un signal à
relire : l'outil ne sait pas si la phrase énonce un fait durable ou raconte
une journée, et ne tranche pas à votre place. 🟡 `nom` en est un autre, et sa
limite est plus dure : un nom d'hôte NU ne se distingue mécaniquement ni d'un
mot ordinaire ni du nom d'un logiciel, donc l'outil ne voit que la forme
pleinement qualifiée. Un miroir de paquets nommé dans un commentaire y
répond, et se confirme d'un coup d'œil ; l'absence de signal ne prouve rien
sur les noms. Dans un fichier de test Python, l'outil lit aussi les chaînes :
une adresse hors des blocs documentaires ou un chemin de compte y sort en 🟡
`chaîne`, parce qu'un gabarit copié d'une vraie configuration se cache là.

Les noms qu'aucune forme ne trahit — client, base, VM, hôte — viennent de
`private/noms_interdits.txt`, que lisent `check_comment_hygiene.py` et le
hook `commit-msg` : un terme par ligne, `#` en tête de ligne pour un
commentaire, comparé sans casse à frontières de LETTRES. Le souligné et les
chiffres comptent pour frontière : un terme trouve `<nom>_prod` et
`copy_<nom>3`, pas `<nom>corp`. `EL_NOMS_INTERDITS` en donne un autre chemin.
Sans ce fichier, aucun nom de client n'est reconnu, et son absence est dite
sur stderr. Il contient les noms mêmes à cacher : `.gitignore` l'ignore, et
seul un dépôt privé le versionne, par un `git add -f` délibéré.

Trois exemples pris dans ce dépôt, leurs noms propres masqués — une règle qui
interdit de nommer ne se cite pas elle-même en clair.

`qemu_manage.py` — la dernière phrase, « Vécu sur « <VM> », annoncée en
<adresse> au lieu de <adresse> », part en entier. Les deux qui la précèdent
disent déjà tout, une fois l'imparfait du récit passé au présent : « une VM
renommée, dont le bail porte encore l'ancien nom d'hôte, SE VOIT attribuer la
passerelle ».

`todo.py` — « recopier « <base_client>_neutralize_upgrade_18 » oblige à
regarder ce qu'on détruit » devient « recopier un nom long oblige à regarder
ce qu'on détruit, là où « o » se tape par réflexe ». L'exemple ne servait qu'à
illustrer « long ».

`qemu_install.py` — le relevé daté des miroirs, qui répondait et qui non tel
jour, part : c'est l'état d'une journée. « Aucun miroir ne réplique tout,
d'où plusieurs entrées plutôt qu'une » reste : c'est la raison d'être de la
liste, et elle est vraie demain.

## Gardes

**Un garde mesure une PROPRIÉTÉ, pas l'orthographe du code.** Épinglé à sa
propre écriture — un fragment d'expression recopié du source — il est vert
le jour où il devrait être rouge, et rouge le jour d'une amélioration. Le
second défaut coûte plus cher : un garde qui rougit à tort est un garde
qu'on apprend à désarmer.

Deux cas pris dans ce dépôt, et ils vont dans les deux sens. Un contrôle
interdisait l'écriture sur disque en comparant quatre chaînes exactes :
`open(path, "wb")` y passait — le littéral cherché n'en est pas un préfixe —
pendant qu'un commentaire nommant l'interdit, comme cette page l'exige, le
faisait rougir. Un autre épinglait un fragment de SQL : il restait vert sur
l'inversion des deux bras d'un `coalesce`, qui casse tout l'appariement, et
rougissait sur un changement de préfixe sans conséquence.

L'épreuve : **muter le code** et regarder. Le défaut d'origine doit rougir,
et une amélioration ne doit pas. Un contrôle positif — « refuser toujours
passerait les trois précédents » — vaut autant que le garde lui-même.

Le même hook `pre-commit` liste les gardes épinglés au texte, sans jamais
bloquer ; l'outil se lance aussi à la main :

```bash
python3 script/analyse/check_guard_shape.py test/
python3 script/analyse/check_guard_shape.py --staged
```

Il laisse les NOMS seuls : `assertIn("run_psql", source)` dit « ce chemin
passe-t-il par là », ce qui est une propriété réelle — l'arbre syntaxique la
tiendrait mieux, mais la signaler noierait le signal. Ce qu'il montre est un
signal à relire, jamais une certitude : l'ordre de deux gestes, par exemple,
ne se lit qu'ainsi.

## Verdicts

**Un verdict jeté se lit comme un succès.** Une fonction qui rend un code de
retour, un refus ou un « contenu inconnu » le rend pour qu'on le lise ;
appelée en instruction nue, sa réponse tombe et l'appelant continue comme si
tout allait bien. C'est ainsi qu'un écran annonce une suppression qu'un garde
venait de refuser, ou qu'une installation part sur une machine dont les
règles de sortie ne se sont pas chargées.

La preuve est DIFFÉRENTIELLE : un appel nu n'est signalé que là où la moitié
au moins des autres appels du même fichier lisent la réponse. Ce dépôt dit
donc lui-même ce qui compte, et une fonction qui traite sa propre panne —
elle interroge, elle rejoue — reste muette sans qu'aucune liste d'exemptions
ait à vieillir.

```bash
python3 script/analyse/check_discarded_verdict.py script/
python3 script/analyse/check_discarded_verdict.py --staged
```

Un appelant a parfois raison d'ignorer ce que les autres lisent. Qu'il le
dise, en une ligne, là où il le fait.

## Git
- Branches : le travail se fait sur une branche `dev/<nom>` tirée de `master`,
  puis fusionnée dans `master` par `git merge --no-ff` (`/git_prepare_merge`
  prépare l'entrée du changelog et le message). Le hook `pre-commit` refuse un
  commit écrit directement sur `master` ; la conclusion d'une fusion, d'un
  cherry-pick, d'un revert ou d'un rebase passe, et `git commit --no-verify`
  reste l'exception légitime
- Pas de submodules Git — utilise **Google Repo** pour les addons
- Manifests XML dans `manifest/` pour chaque version Odoo
- Format de commit : `[TYPE] scope: subject`, sujet **en anglais**, à
  l'impératif, 72 caractères au plus. Tags réellement utilisés : `[UPD]`,
  `[FIX]`, `[ADD]`, `[IMP]`, `[REF]`.
- **Trois conventions, selon le dépôt** : tout ce qui suit vaut pour ERPLibre
  et pour les dépôts d'addons qui ne sont ni à Odoo ni à l'OCA. Le cœur
  `odoo<version>/odoo` suit la convention d'Odoo, un dépôt OCA (ou un fork
  d'un dépôt OCA) celle de l'OCA, en anglais seulement : toutes deux sont
  dans la skill `odoo-git` et son `ERPLIBRE.md`.
  `python3 script/git/commit_convention.py <dépôt> --explain` donne la
  classe d'après les manifestes. `Assisted-by:` et l'interdit de
  l'identifiant valent dans les trois.
- **Nommer les fichiers à l'indexation, jamais `git add -A`** : `private/`,
  qui porte les données de client, n'est ignoré qu'en partie, si bien qu'un
  ratissage l'indexe ; or il ne se commite que sur un dépôt PRIVÉ. `tasks/`
  n'est pas versionné, exprès. Un ratissage emporte aussi ce qui est en cours
  ailleurs dans le checkout, sous un sujet qui ne le couvre pas. `git add -p`
  quand un fichier porte deux sujets.

### Le sujet

Le sujet est lu cent fois pour une fois que le corps l'est — `git log
--oneline`, un blame, une note de version, un bisect. Il a une seule tâche :
dire **sur quoi porte le code**.

L'épreuve : le lire seul, sans diff ni corps. Sait-on quelle partie du système
est en jeu, et ce qui y est désormais différent ? Sinon il n'est pas fini.

Nommer la chose, puis ce qui change pour elle. Le symptôme, le message d'erreur
cité et la métaphore sont des PREUVES, et une preuve va dans le corps — un
sujet bâti sur elles se lit bien et n'apprend rien. La portée dit OÙ, les mots
après le deux-points doivent dire QUOI.

Le sujet résume le commit ENTIER, pas sa plus grosse pièce. S'il lui faut un
« et » entre deux choses sans rapport, c'étaient deux commits.

Si le travail n'entre décidément pas dans une phrase de 72 caractères, ne pas
en écrire une amputée : des **mots-clés qui résument**, séparés par des
virgules, en disent plus dans la même place — `[FIX] proxmox: pmxcfs down,
pvesm silent, diagnosis at the source`. C'est un repli, pas un défaut : la
phrase reste préférable quand elle tient.

Un garde-fou refuse le mécanique. Sur le sujet : tag absent, plus de 72
caractères, ouverture sur une citation. Sur le corps : plus de 10 lignes pour
une langue, une adresse IP, un courriel, un chemin de compte. Sur l'ordre des
langues : un marqueur `--- EN ---`, une section française qui ne s'ouvre pas
sur le sujet traduit sous le même tag. Que le sujet soit bien en anglais
reste à l'auteur. Ce qui reste un jugement — « ce corps raconte-t-il
l'enquête » — n'est vérifié par personne.

```bash
git config core.hooksPath script/git/hooks   # une fois par clone
git commit --no-verify                       # exception légitime
```

Le mode d'emploi complet, avec des exemples avant/après pris dans l'historique
de ce dépôt, est dans `conf/template_claude_commands_commit.md`.

### Tout commit assisté par IA

Quatre exigences, sans exception — `AI_POLICY.md` en donne la raison :

- Trailer `Assisted-by: <modèle>`, une ligne par modèle. C'est **binaire** :
  il y a eu IA ou non, aucun seuil à apprécier.
- **Jamais** d'IA dans `Co-authored-by:` — ce champ est réservé aux humains.
- **Jamais** de `Claude-Session:`, ni d'aucun trailer qui renvoie à une
  session ou à une conversation : `Assisted-by:` est le seul trailer d'IA. Un
  lien de session mène à un échange privé, illisible pour qui lit le dépôt,
  et qui porte l'enquête que le message laisse dans `tasks/`.
- Message **bilingue, l'anglais d'abord** : le sujet et le corps en anglais,
  puis `--- FR ---`, puis le sujet traduit en français sous le même tag, puis
  le corps traduit. `--- EN ---` n'existe plus : l'ordre ne varie jamais.

Court et direct : **8 lignes par langue**, 10 est un plafond. Le corps dit
pourquoi c'était nécessaire, puis s'arrête. Rien de ce que le diff montre
déjà ; on garde le mode de défaillance, le chiffre qui borne et la
vérification. Le bilinguisme achète la concision, il ne l'excuse pas.

Le corps obéit aux mêmes deux règles que les commentaires : **rien
d'identifiant**, et **le fonctionnement plutôt que l'enquête**. Le corps dit
ce que le code fait ou refuse DÉSORMAIS ; il ne raconte ni la séance, ni les
hypothèses écartées, ni qui s'est trompé. Une mesure se généralise à sa classe
de situation — « sur une base de production », jamais son nom.

Le mode d'emploi complet — résolution dynamique du modèle, gabarit, identité
git, taille des correctifs — est dans
`conf/template_claude_commands_commit.md`, déployable en `/commit` par
`TODO › Execute › GPT code › Claude configs`.
