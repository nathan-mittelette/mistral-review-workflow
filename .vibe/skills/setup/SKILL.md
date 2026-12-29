---
name: setup
description: >-
  Use when the user asks to install, configure, or deploy this Mistral Review
  repository on GitHub and Mistral Studio, or invokes `/setup`. Guides CLI
  preflight, private GitHub App manifest creation, worker deployment, Mistral
  webhook/trigger/secret wiring, and verification without automating browser-only
  confirmations or exposing credentials.
user-invocable: true
---

# Setup GitHub + Mistral

Cette skill configure **ce dépôt** (Mistral Review) sur le compte GitHub et le
workspace Mistral de l'utilisateur. Elle est invocable avec `/setup`.

## Contrat de sécurité et d'exécution

- Exécuter depuis la racine du dépôt, celle qui contient `mistral.json`,
  `package.json` et `pyproject.toml`. Ne pas lancer le setup depuis un sous-dossier.
- Les fichiers de `templates/` sont des modèles versionnés. Ne jamais les remplir
  avec de vraies valeurs : copier et rendre chaque fichier dans `/.setup/`.
- `/.setup/` est local et ignoré par Git et par Docker. Y écrire les réponses, les
  réponses d'API et les credentials avec `umask 077` et des permissions `600`.
  Vérifier avec `git check-ignore` et `git status --short` avant toute commit.
- Ne jamais demander à l'utilisateur de coller un PEM, un `client_secret`, un
  `webhook_secret` ou une `MISTRAL_API_KEY` dans le chat. Ne jamais les afficher
  dans les logs, les commandes avec valeur en clair ou les résumés.
- Demander une confirmation avant chaque action externe : création/installation
  de la GitHub App, commit ou push, déploiement, création de webhook/trigger,
  création ou modification de secrets et remplacement d'une URL de webhook.
- En cas de reprise, réutiliser les fichiers `.setup/` et rechercher les ressources
  déjà créées. Ne pas rejouer aveuglément un POST qui pourrait créer un doublon.
- La création et l'installation de la GitHub App nécessitent une validation dans
  le navigateur. Ne jamais prétendre qu'un PAT permet de les faire silencieusement.

Lire `templates/README.md` pour la signification des placeholders, les valeurs par
défaut et les limites des fichiers Mistral.

## 1. Préflight et authentification

### 1.1 Vérifier les outils

Vérifier au minimum `gh`, `mistral`, `git`, `curl` et `python3` avec
`command -v`. Vérifier aussi `bun` et `uv` avant les contrôles locaux ; respecter
le Bun épinglé par `packageManager` et les wrappers du dépôt.

Si `gh` est absent, proposer les instructions officielles
(<https://github.com/cli/cli#installation>, ou `brew install gh` sur macOS avec
Homebrew) et demander avant toute installation. Si `mistral` est absent, proposer
la commande officielle documentée :

```bash
curl -fsSL https://mistral.ai/cli/install.sh | bash
```

Ne pas exécuter ces installations sans accord. Après installation, **s'arrêter**
et demander à l'utilisateur de faire lui-même `gh auth login` et/ou
`mistral login`, puis de relancer `/setup`. Ne pas tenter de compléter une
authentification interactive à sa place.

### 1.2 Vérifier les sessions

Exécuter les contrôles en lecture seule :

```bash
gh auth status
mistral whoami --json
mistral context show
```

Parser le JSON de `mistral whoami` plutôt que son seul code de sortie : les champs
utiles sont `signedIn`, `expired` et `apiKeySet`. Si la session est absente ou
expirée, demander `mistral login`. Sur une machine sans navigateur, l'utilisateur
peut créer une clé dans Mistral Console puis utiliser `mistral login --api-key -`.
La CLI ne lit pas le `.env` du projet pour son authentification.

Pour les appels `curl` Mistral, vérifier séparément que `MISTRAL_API_KEY` est
présente dans l'environnement, sans afficher sa valeur. Une session `mistral
login` ne suffit pas nécessairement à alimenter les appels API. Si la clé est
absente, proposer les étapes Studio ou demander à l'utilisateur de l'exporter
localement ; ne pas la lui demander dans la conversation.

### 1.3 Vérifier le dépôt et la cible

Lire `mistral.json`, `git remote -v`, `git status --short` et, si possible,
`mistral apps modules --json`. Vérifier :

- la présence d'un remote GitHub `origin` et d'un commit poussé ;
- que l'arbre est propre avant le déploiement, fichiers non suivis inclus ;
- que la GitHub App **de déploiement Mistral** est connectée au compte Mistral et
  installée sur le dépôt. Elle est distincte de la GitHub App de review ;
- l'organisation et le workspace affichés par `mistral context show`.

Le `mistral.json` de ce dépôt peut déjà contenir `deployment.organizationId` et
`deployment.workspaceId`. Ne pas les écraser silencieusement. Faire confirmer la
cible, y compris le workspace qui sera facturé. Pour déployer une app séparée,
la procédure documentée demande de retirer le bloc `deployment`, de committer et
pousser ce changement, puis de redéployer ; ne le faire qu'après accord explicite.

Si le dépôt n'existe pas encore sur GitHub, la création du dépôt reste un choix de
l'utilisateur. Avec son accord seulement, la commande documentée est :

```bash
gh repo create <owner>/<name> --private --source . --remote origin --push
```

## 2. Poser les questions et rendre les templates

Utiliser `ask_user_question` pour les choix, en regroupant les questions et en
proposant les défauts ci-dessous. Ne pas redemander une valeur déjà déduite et
validée.

1. **GitHub App** : nouvelle app par manifeste (défaut) ou app existante ; compte
   personnel ou organisation ; owner ; dépôt `owner/repository` ; nom de l'app
   (`mistral-review` par défaut) ; URL d'accueil (URL du dépôt par défaut).
   La visibilité est **privée** (`public: false`) par défaut. Expliquer qu'une app
   privée ne peut être installée que par son owner avant tout changement.
2. **Déclenchement** : événements `issue_comment` et/ou `pull_request` ; actions
   `created`, `opened`, `reopened`, `synchronize` ; mot-clé ; repositories et
   auteurs autorisés. Les seuls événements supportés par ce worker sont
   `issue_comment` et `pull_request`. Les actions supportées sont `created` pour
   `issue_comment`, et `opened`, `reopened`, `synchronize` pour `pull_request`.
   Refuser ou faire corriger toute autre valeur au lieu de laisser une configuration
   silencieusement ignorée.
3. **Bot** : déduire le login depuis le slug retourné par GitHub, généralement
   `<slug>[bot]`, et le mot-clé `@<slug>`. Faire confirmer ces valeurs après la
   création ; ne pas supposer que le nom saisi est toujours le slug final.
4. **Review** : mode `general` ou `security`, modèle `mistral-5-flash`, effort
   `max`, publication inline et résumé activés par défaut. Les budgets et chemins
   de prompts reprennent les défauts de `packages/py/env/src/env/review.py` ; ne
   demander une modification avancée que si l'utilisateur le souhaite.
5. **Mistral** : organisation, workspace, nom d'app, nom du deployment, nom du
   workflow, nom du webhook et titre du trigger. Défauts de ce dépôt :
   `mistral-review`, `mistral-review-worker`, `mistral-review`, `mistral-review`
   et `Mistral Review`. Faire confirmer que le nom du workflow est distinct du
   nom du deployment.

Copier `templates/setup-answers.json` vers `.setup/setup-answers.json` et remplir
les placeholders `{{...}}` avec les réponses non sensibles. Rendre ensuite :

- `.setup/review.env` depuis `templates/review.env` ;
- `.setup/github-app-manifest.json` depuis `templates/github-app-manifest.json` ;
- `.setup/mistral-webhook.json`, `.setup/mistral-trigger.json` et
  `.setup/mistral-deployment-secrets.json` lorsque les valeurs correspondantes
  sont connues.

Utiliser des transformations JSON pour les tableaux et objets, pas des remplacements
textuels qui cassent le JSON. Valider chaque JSON sans afficher les credentials.
Pour le worker local, `GITHUB_APP_PRIVATE_KEY_PATH` doit pointer vers le PEM local ;
pour le worker managé, ne pas écrire le PEM dans `.env`, mais créer et binder un
secret workspace. Ne pas écraser le `.env` généré par les capabilities : fusionner
seulement les clés nécessaires et préserver les autres réglages.

Comparer la configuration rendue aux défauts du code. Chaque override nécessaire au
worker managé (`GITHUB_APP_BOT_LOGIN`, `TRIGGER_EVENTS`, `TRIGGER_ACTIONS`,
`TRIGGER_KEYWORD`, allowlists, etc.) doit avoir un secret workspace et un binding ;
sinon il ne sera pas appliqué au deployment.

## 3. Créer ou réutiliser la GitHub App de review

### Nouvelle app avec le manifeste

1. Démarrer un serveur de callback éphémère uniquement sur `127.0.0.1`, avec un
   port libre, avant d'ouvrir le formulaire. Générer un `state` aléatoire avec
   `secrets.token_urlsafe(32)`, le conserver dans `.setup/` et utiliser une
   redirect_url de la forme `http://127.0.0.1:<port>/github/manifest/callback`.
   Le callback doit enregistrer le `code` et le `state` localement, sans les
   afficher, et ne doit exposer aucun credential.
2. Rendre le manifeste avec la redirect_url du callback. Pour une nouvelle
   installation, utiliser temporairement `https://example.com/github/webhook`
   dans `hook_attributes.url` si l'URL Mistral n'existe pas encore, et **ne pas
   installer l'app avant le câblage final**. Ne jamais utiliser `localhost` comme
   webhook de production. Ne pas renseigner `setup_url` : ne jamais faire confiance
   à un `installation_id` reçu en query string.
3. Rendre `templates/github-app-registration.html` dans `.setup/`. Échapper le
   JSON pour le HTML et encoder le `state` dans l'URL. Le formulaire doit faire un
   POST vers `https://github.com/settings/apps/new` pour un compte personnel, ou
   `https://github.com/organizations/<org>/settings/apps/new` pour une organisation.
   Ouvrir le fichier dans le navigateur de l'utilisateur et lui demander de vérifier
   le manifeste puis de cliquer sur **Create GitHub App**.
4. À la réception du callback, comparer le `state` reçu à celui enregistré avec une
   comparaison constante, puis échanger le code dans l'heure. Ne pas utiliser
   l'authentification utilisateur pour cet échange :

   ```bash
   curl --fail --silent --show-error \
     -X POST \
     -H 'Accept: application/vnd.github+json' \
     -H 'X-GitHub-Api-Version: 2022-11-28' \
     "https://api.github.com/app-manifests/${CODE}/conversions" \
     --output .setup/github-app-credentials.json
   ```

   Lire `${CODE}` depuis le fichier local du callback, pas depuis le chat. La
   réponse contient notamment `id`, `slug`, `client_id`, `client_secret`,
   `webhook_secret` et `pem`. La valider sans afficher les valeurs sensibles,
   extraire le PEM dans `.setup/github-app.pem` en mode `600`, et mettre à jour le
   login du bot à partir du slug réel.
5. Conserver le `webhook_secret` pour l'étape Mistral. Il est généré par GitHub :
   le manifeste ne permet pas de choisir sa valeur. Ne pas le binder au worker.

### App existante

Demander à l'utilisateur de créer ou compléter localement
`.setup/github-app-credentials.json` à partir du template, sans passer par le chat.
Vérifier la présence des champs requis, les permissions, les événements et
l'installation sur le dépôt. Ne pas recréer une app si des credentials locaux sont
déjà utilisables.

## 4. Déployer et câbler Mistral

L'ordre recommandé évite de perdre des événements pendant la configuration :

```text
GitHub App créée (non installée)
  -> worker déployé et secrets bindés
  -> webhook Mistral créé avec le secret GitHub
  -> trigger créé vers le workflow déployé
  -> URL du webhook GitHub remplacée par l'URL Mistral
  -> installation GitHub App puis test de bout en bout
```

### 4.1 Déployer le worker

Avant le déploiement, exécuter les contrôles demandés par le dépôt si les
outils sont disponibles :

```bash
bun run install-all
bun run check
bunx nx run worker:semgrep
```

Ne pas utiliser un `bun install` ou un `uv sync` nu à la place des wrappers.
Demander avant de committer/pousser les fichiers de la skill ou toute autre
modification. Le déploiement construit le commit poussé, pas les changements
locaux ; ne pas utiliser `--from-disk` pour contourner un arbre sale.

Après confirmation de l'organisation et du workspace, lancer `mistral apps deploy`
depuis la racine. Sur une première exécution non interactive, utiliser
les flags `--organization` et `--workspace` après validation. `--yes` peut
committer et pousser `mistral.json` : ne l'utiliser qu'avec un accord explicite.
Le deployment se nomme normalement `<app>-<module>`, ici
`mistral-review-worker`, mais lire le nom réellement retourné.

Le rollout peut durer jusqu'à 15 minutes. Le suivre avec un processus en arrière-plan
et les logs ; en cas de timeout, vérifier le statut avec `mistral apps logs worker`
ou `mistral apps logs worker --build` au lieu de relancer le déploiement.

### 4.2 Créer et binder les secrets

Dans Mistral Studio **Secrets Manager**, faire créer par l'utilisateur au minimum
deux secrets workspace : l'ID de la GitHub App et son PEM. Utiliser les noms rendus
dans `.setup/setup-answers.json`. Ne jamais mettre le `webhook_secret` dans ces
bindings.

Après le déploiement, binder `GITHUB_APP_ID` et `GITHUB_APP_PRIVATE_KEY` avec le
payload `.setup/mistral-deployment-secrets.json`. L'API actuelle attend
`spec.secrets` ; la forme imbriquée `spec.backend_spec.secrets` est dépréciée.
Ajouter les bindings de tous les overrides de review nécessaires.

**La liste `spec.secrets` remplace toutes les bindings existantes.** Avant tout
PATCH, lire le deployment et fusionner la liste complète, y compris les bindings
sans rapport à ce setup. Ne jamais envoyer le template partiel tel quel sur un
deployment existant. Après modification d'un secret, redémarrer le deployment par
le moyen documenté ou dans Studio, puis vérifier les logs.

### 4.3 Créer le webhook Mistral

Rendre `.setup/mistral-webhook.json` avec le `webhook_secret` retourné par GitHub,
puis, après confirmation et recherche de doublons :

```bash
curl --fail --silent --show-error \
  -X POST https://api.mistral.ai/v1/webhooks \
  -H "Authorization: Bearer ${MISTRAL_API_KEY}" \
  -H 'Content-Type: application/json' \
  --data-binary @.setup/mistral-webhook.json \
  --output .setup/mistral-webhook-response.json
```

Conserver la réponse en mode `600` et extraire seulement l'ID et l'URL pour la
suite. Si l'API n'est pas disponible ou si la clé n'est pas exportée, faire créer
le webhook GitHub dans Studio **Webhooks** avec exactement le même secret, puis
reprendre avec les valeurs retournées. Ne pas afficher la réponse brute si elle
contient le secret.

### 4.4 Créer le trigger

Rendre `.setup/mistral-trigger.json` avec :

- `event_source_id` = ID du webhook Mistral ;
- `handler` = `workflows` ;
- `action.primitive_id` = nom du **workflow** (`mistral-review` par défaut), pas
  le nom du deployment ;
- `action.type` = `start_workflow` ;
- `owner_type` = `workspace` et `filters` = `null`.

Après confirmation et recherche de doublons, envoyer ce payload à
`POST https://api.mistral.ai/v1/triggers` avec la même authentification API. Le
filtrage des événements reste volontairement dans l'activité Python : ne pas ajouter
de filtres Mistral qui contourneraient les allowlists et les contrôles anti-boucle.

### 4.5 Relier GitHub au webhook Mistral

Dans les réglages de la GitHub App, remplacer l'URL temporaire par l'URL HTTPS
retournée par Mistral, garder le content type JSON et conserver exactement le même
secret. Faire confirmer ce remplacement s'il existait déjà une URL de production.

L'alternative API documentée est `PATCH /app/hook/config` avec un JWT signé par le
PEM de l'app, pas avec un PAT ou un token d'installation. Ne l'utiliser qu'après
avoir vérifié le schema courant et généré un JWT valide (`RS256`, `iat` dans le
passé proche, expiration inférieure à 10 minutes). Ne jamais envoyer la valeur
masquée `********` comme secret. Le chemin UI est le défaut lorsque ce JWT n'est
pas déjà disponible.

Installer ensuite l'app depuis `https://github.com/apps/<slug>/installations/new`
et sélectionner le compte et le dépôt. Vérifier l'installation avec `GET
/app/installations` authentifié par le JWT de l'app ou par une livraison signée ;
ne pas utiliser une éventuelle query string `installation_id` comme preuve.

## 5. Vérification finale

Avec l'accord de l'utilisateur, créer une PR de test ou commenter sur une PR de
test avec `@<slug> review` (ou `@<slug> security`). Vérifier ensuite :

- la livraison GitHub et sa signature ;
- l'événement dans `GET /v1/triggers/<trigger-id>/events` ;
- l'exécution du workflow et les logs avec `mistral apps logs worker` ;
- le commentaire de statut, les commentaires inline et le résumé sur la PR ;
- l'absence de doublon lors d'une redelivery et la raison `ignored` si l'événement
  est filtré.

Ne pas déclarer le setup terminé sur la seule base d'un déploiement réussi : le
test doit prouver la chaîne GitHub -> webhook -> trigger -> workflow -> publication.
Donner à l'utilisateur les URLs et identifiants non sensibles, les étapes manuelles
restantes et l'emplacement local des credentials, sans jamais donner leurs valeurs.

## Dépannage

| Symptôme | Action |
| --- | --- |
| CLI absente ou session invalide | Installer avec accord, puis faire `gh auth login` / `mistral login` par l'utilisateur et relancer `/setup`. |
| `No deploy target` | Lire `mistral context show`, faire confirmer org/workspace, puis utiliser les flags documentés ; ne pas deviner la cible. |
| Arbre sale ou commit non poussé | Faire committer/pousser avec accord ; ne pas utiliser `--from-disk` pour contourner le contrôle. |
| `github_repository_not_found` | Vérifier la connexion GitHub de Mistral et l'installation de **sa** GitHub App sur le dépôt. |
| 403/404 pendant la review | Vérifier l'installation de la GitHub App de review, le dépôt autorisé, les permissions et `GITHUB_APP_ID`. |
| Signature webhook refusée | Vérifier que GitHub et le webhook Mistral utilisent exactement le même secret ; ne pas binder ce secret au worker. |
| Aucun workflow ne démarre | Vérifier l'ID du webhook, le trigger et `primitive_id` (workflow, pas deployment), puis lire les événements du trigger. |
| Un override n'est pas pris en compte | Vérifier le binding complet et redémarrer le deployment après changement de secret. |
| Doublon après reprise | Réutiliser `.setup/` et les ressources existantes au lieu de rejouer les POST. |
