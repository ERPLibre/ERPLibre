# /mobile — Guide de développement mobile ERPLibre

Tu travailles sur l'application mobile ERPLibre Home.

**Répertoire de travail :** `mobile/erplibre_home_mobile/`

---

## Stack technique

| Couche | Technologie |
|--------|-------------|
| UI | OWL 2.x (`@odoo/owl`) |
| Natif | Capacitor 8 |
| Build | Vite 6 |
| Tests | Vitest 3 |
| Lang | TypeScript |
| DB | SQLite (`@capacitor-community/sqlite`) |
| i18n | `src/i18n/fr.ts` + `src/i18n/en.ts` |

---

## Structure `src/`

```
src/
├── components/       # Composants OWL (1 dossier par composant)
│   ├── <nom>/        # <nom>_component.ts + <nom>_component.scss
│   └── ...
├── services/         # Logique métier + accès DB
├── models/           # Interfaces TypeScript (Note, Tag, Server…)
├── plugins/          # Wrappers Capacitor natifs
├── i18n/             # Traductions fr.ts / en.ts / index.ts
├── constants/        # Constantes partagées
├── utils/            # Utilitaires purs
├── __tests__/        # Tests Vitest (un fichier par service)
└── __mocks__/        # Mocks Capacitor pour les tests
```

---

## Conventions

### Composants OWL
- Nom de fichier : `snake_case_component.ts` + `.scss`
- Classe : `PascalCaseComponent extends Component`
- Template inline via `xml\`...\`` (pas de fichiers XML séparés)
- Générer un nouveau composant :
  ```bash
  cd mobile/erplibre_home_mobile
  npm run gencomp -- <NomComposant> [chemin/relatif]
  # Exemple : npm run gencomp -- NoteEditor note/editor
  ```

### Services
- Une classe par service, instanciée en singleton dans `appService.ts`
- Méthodes `async`/`await`, pas de callbacks
- Accès DB uniquement via `DatabaseService`

### Migrations DB
- Format version : `YYYYMMDDNN` (ex: `2026041401`)
- Fichiers dans `src/services/migrations/`
- Chaque migration : classe avec `version`, `up()`, et description
- `MigrationService` gère l'ordre et l'historique

### i18n
- Clés dans `src/i18n/fr.ts` et `src/i18n/en.ts`
- Utiliser `t("clé")` via l'import de `src/i18n/index.ts`
- Langue par défaut : français

### Tests
- Un fichier `<service>.test.ts` par service dans `src/__tests__/`
- Mocks Capacitor dans `src/__mocks__/`
- Lancer : `npm test` (dans `mobile/erplibre_home_mobile/`)

---

## Commandes essentielles

```bash
# Depuis mobile/erplibre_home_mobile/
npm install              # Installer dépendances
npm run build            # Build production
npm run build:dev        # Build développement
npm run start            # Dev server web
npm test                 # Vitest (tests unitaires)

# BSR = Build + Sync + Run (Android)
npm run bsr              # node scripts/bsr.js

# Capacitor
npx cap sync             # Sync web → natif
npx cap run android      # Lancer sur Android
npx cap open android     # Ouvrir Android Studio
```

---

## Points d'attention

- **Pas d'Ionic** — UI 100% OWL + CSS/SCSS custom
- **Plugins natifs** dans `src/plugins/` : wrapper TS autour des plugins Capacitor
- **Biométrie** : `@aparajita/capacitor-biometric-auth` (auth locale sans serveur)
- **Stockage sécurisé** : `capacitor-secure-storage-plugin` (tokens, clés)
- **SQLite** : toujours passer par `DatabaseService`, jamais directement
- **Offline-first** : sync avec ERPLibre via `syncService.ts`
- **Banc d'essai** (TODO › Execute › Mobile › [20]) : Odoo 18 jetable, ntfy,
  répondeur STUN `script/todo/mobile_bench_stun.py` et pair web d'appel
  `script/todo/mobile_bench_callpeer.py` ; mode d'emploi dans
  `script/todo/README.md`
- **Sonde d'appel** (TODO › Execute › Mobile › [7]) :
  `./mobile/compile_and_run.sh --bench --call-probe` construit l'APK du banc
  avec la sonde, depuis le dépôt de l'app ou un de ses worktrees qui la porte
  (`MOBILE_APP_DIR`) ; l'action [2] ferme l'app (`am force-stop`, coupe un
  appel en cours), puis vérifie sur l'appareil qu'un lancement `spike_join`
  est ignoré (`join_ignored` dans logcat). Le même [7] propose d'abord le
  banc [2] : la vraie app aux appels vocaux allumés,
  `CALL_VOICE=1 ./mobile/compile_and_run.sh --bench`, depuis un dépôt dont
  `vite.config.ts` lit `CALL_VOICE` ; c'est l'APK que mesure
  `long_test/mobile_bench_calls_spike.py --measure m5 --app call`.
  `CALL_VOICE=1` exige `--bench` et compile le web en mode développement
  (`npm run build:dev`), qui garde les lignes `[call]`
- **RAM et CPU des applis** (TODO › Execute › Mobile › [18]) : classement
  par paquet, RAM de `dumpsys meminfo` (PSS, sinon RSS), CPU d'une itération
  de `top` (repli `dumpsys cpuinfo`), lu par `script/todo/mobile_app_top.py`
- **Ports réseau des applis** (TODO › Execute › Mobile › [19]) : sockets à
  l'écoute, exposés d'abord, et connexions établies, chacun avec son uid et
  son paquet ; `ss`, sinon `netstat`, sinon `/proc/net`, lus par
  `script/todo/mobile_app_ports.py`
- **SDK Android et JDK** : `mobile/erplibre_home_mobile/install-android.sh`
  les installe, sur apt, dnf, pacman ou zypper : le JDK de
  `android/app/capacitor.build.gradle`, la plateforme et les build-tools de
  `compileSdkVersion`, le NDK, sous `~/Android/Sdk` à défaut
  d'`ANDROID_HOME`, avec un bloc balisé dans `~/.bashrc`. Il n'installe que
  ce qui manque, donc se relance. `--print-sdk-root`, `--print-java-home` et
  `--check` répondent sans rien installer. `./mobile/install_mobile_dev.sh`
  le lance ; `./mobile/compile_and_run.sh` l'interroge en premier
  (`script/mobile/lib_android_sdk.sh`), exporte `ANDROID_HOME` et
  `JAVA_HOME`, et pose une seule question pour ce qui manque. Un
  installateur antérieur à ces options n'est jamais lancé
- **Envoyer musique et vidéos** (TODO › Execute › Mobile › [37]) : fichiers
  ou dossiers de l'ordinateur poussés par `adb push` dans un dossier d'album
  sous `/sdcard/Music` (ou un autre dossier du stockage partagé), chaque
  fichier reconnu à ses octets, un nom déjà pris gardé avec « (2) », lus par
  `script/todo/mobile_media_push.py`. Deux navigateurs urwid
  (`todo_file_browser.PathPicker`, puis `FolderPicker` sur
  `mobile_media_push.PhoneBackend`, confiné à `/sdcard` et aux cartes)
  choisissent les sources et le dossier ; `t` ou l'absence d'urwid ramène
  les questions
- **Compilation native, protoc et flatc hôtes** : le manifeste fige
  sentencepiece `v0.2.3` et whisper.cpp `v1.9.6`. sentencepiece `v0.2.3`
  récupère protobuf et flatbuffers et exige un `protoc` et un `flatc`
  construits pour l'hôte, dans les versions exactes de son CMakeLists.
  `android/tools/build-host-tools.sh` les construit une fois par machine dans
  `~/.cache/erplibre/<outil>-<version>/`, partagé par tous les worktrees ;
  `--print-path protoc|flatc` en donne le chemin (vide : non requis), que
  Gradle lit. Depuis la racine d'ERPLibre, `./mobile/compile_and_run.sh` les
  vérifie avant le bundle web, juste après le SDK
  (`script/mobile/lib_host_tools.sh`), et pose une seule question pour ce
  qui manque ; sans terminal, il s'arrête avec la commande.
  Jamais le `protobuf-compiler` ni le `flatbuffers-compiler` du système,
  d'autres versions.
  `BUNDLE_SKIP_WHISPER=1` saute toute la compilation native

---

## Tâche demandée

$ARGUMENTS
