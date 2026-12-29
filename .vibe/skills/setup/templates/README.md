# Templates du setup

Ces fichiers sont des modèles versionnés. Ils contiennent des placeholders
`{{NOM_DU_PLACEHOLDER}}` et aucune credential réelle. Ne jamais les modifier avec
les réponses ou les secrets d'un utilisateur.

## Règles de rendu

1. Copier les modèles dans `/.setup/`, puis remplacer les placeholders dans les
   copies. Le dossier `/.setup/` est ignoré par Git et par Docker et doit rester local.
2. Utiliser `umask 077` et chmod `600` pour les fichiers contenant des credentials
   ou des réponses d'API. Ne jamais afficher ces fichiers dans le chat ou les logs.
3. Pour les fichiers JSON, modifier les valeurs avec un parseur JSON. Les tableaux
   `default_events` et les listes de bindings ne doivent pas être rendus par une
   substitution texte approximative.
4. Valider le JSON et vérifier qu'il ne reste aucun placeholder avant d'utiliser un
   fichier. Ne pas considérer un template comme une configuration directement
   exécutable.
5. Ne pas copier `review.env` par-dessus le `.env` généré par les capabilities.
   Fusionner uniquement les clés nécessaires dans le `.env` local, qui est ignoré.

## Fichiers

| Template | Utilisation |
| --- | --- |
| `setup-answers.json` | Réponses non sensibles et défauts ; copier dans `.setup/setup-answers.json`. |
| `github-app-manifest.json` | Manifeste de création de la GitHub App ; `public` reste `false` par défaut. |
| `github-app-registration.html` | Formulaire POST local pour lancer la création par manifeste dans le navigateur. |
| `github-app-credentials.json` | Forme des valeurs retournées par GitHub ; ne rendre que dans `.setup/`, jamais dans ce dossier de templates. |
| `review.env` | Fragment de configuration locale du worker ; ne contient pas le PEM lui-même. |
| `mistral-webhook.json` | Payload `POST /v1/webhooks` ; le secret est rendu uniquement dans `.setup/`. |
| `mistral-trigger.json` | Payload `POST /v1/triggers` vers le workflow déployé. |
| `mistral-deployment-secrets.json` | Payload de binding `PATCH /v1/workflows/deployments/<name>` ; à fusionner avec les bindings existants. |

## Valeurs supportées par cette app

- Événements GitHub : `issue_comment`, `pull_request`.
- Actions : `created` pour `issue_comment` ; `opened`, `reopened`, `synchronize`
  pour `pull_request`.
- Permissions du manifeste : `contents: read`, `issues: write`,
  `pull_requests: write`. GitHub accorde automatiquement la permission `metadata`
  en lecture.
- Workflow : `mistral-review`. Deployment par défaut : `mistral-review-worker`.
  Ce sont deux identifiants différents.

Les autres réglages reprennent les défauts de
`packages/py/env/src/env/review.py`. Tout override nécessaire au worker managé doit
être créé comme secret workspace puis ajouté aux bindings du deployment.

## Pourquoi plusieurs fichiers Mistral ?

`mistral.json` décrit l'app, ses modules et la cible de déploiement. Il ne crée pas
la GitHub App de review, les secrets workspace, le webhook ou le trigger. Le worker
est déployé avec `mistral apps deploy` ; les autres ressources utilisent Studio ou
les endpoints documentés.

Le manifeste GitHub ne permet pas de choisir le `webhook_secret` : GitHub le
génère et le retourne lors de l'échange du code. Pour éviter une dépendance
circulaire avec l'URL du webhook Mistral, le parcours par défaut :

1. créer l'app avec une URL temporaire et sans l'installer ;
2. déployer le worker et créer le webhook Mistral avec le secret retourné ;
3. créer le trigger ;
4. remplacer l'URL GitHub par l'URL Mistral ;
5. installer l'app et tester la chaîne complète.

Ne pas utiliser `localhost` comme URL de webhook publique. Ne pas renseigner
`setup_url` et ne jamais faire confiance à un `installation_id` reçu dans une query
string sans vérification de l'installation.

## Bindings de secrets

Le payload utilise la forme actuelle `spec.secrets`. La forme
`spec.backend_spec.secrets` est dépréciée. La liste envoyée au PATCH remplace tous
les bindings : lire le deployment et conserver les bindings existants avant
l'envoi. Ne jamais envoyer le template partiel tel quel sur une app partagée.

Le `webhook_secret` sert uniquement à GitHub et au webhook Mistral. Il ne doit pas
être bindé au worker. Le PEM et l'ID de la GitHub App sont, eux, nécessaires au
worker via `GITHUB_APP_PRIVATE_KEY` et `GITHUB_APP_ID`.
