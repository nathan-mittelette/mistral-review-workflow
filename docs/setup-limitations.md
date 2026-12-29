# Setup GitHub + Mistral : synthèse et limites

## Objectif initial

L’objectif du dépôt est de permettre à une personne de déployer Mistral Review sur **ses propres** ressources GitHub et Mistral, sans devoir comprendre toute la chaîne d’intégration à l’avance.

La skill `setup` devait notamment :

1. vérifier la présence de `gh` et de la CLI `mistral`, proposer leur installation et laisser l’utilisateur faire les authentifications ;
2. poser des questions sur l’application, le bot, les événements et les actions de déclenchement ;
3. remplir des templates versionnés avec les réponses ;
4. créer une GitHub App privée par défaut et récupérer ses identifiants ;
5. déployer le worker Mistral, puis configurer les secrets, le webhook et le trigger ;
6. vérifier la chaîne complète GitHub → Mistral → workflow → commentaire de review.

## Ce qui a été réalisé

### Skill et templates

La skill projet `setup` est définie dans `.vibe/skills/setup/SKILL.md`. Elle est marquée `user-invocable` et décrit un parcours guidé :

- préflight des outils et des sessions ;
- questions et valeurs par défaut ;
- manifeste GitHub App avec `public: false` ;
- permissions `contents: read`, `issues: write` et `pull_requests: write` ;
- événements `issue_comment` et `pull_request` ;
- déploiement du worker avec `mistral apps deploy` ;
- payloads pour le webhook, le trigger et les bindings de secrets ;
- vérifications et dépannage.

Les templates se trouvent dans `.vibe/skills/setup/templates/` :

- `setup-answers.json` ;
- `github-app-manifest.json` ;
- `github-app-registration.html` ;
- `github-app-credentials.json` ;
- `review.env` ;
- `mistral-webhook.json` ;
- `mistral-trigger.json` ;
- `mistral-deployment-secrets.json` ;
- `README.md` expliquant leur rendu.

Les réponses et credentials sont prévus pour être rendus dans `.setup/`, et non dans les templates versionnés. `.setup/` a été ajouté à `.gitignore` et à `.dockerignore` afin de limiter les risques de commit ou d’inclusion dans une image Docker.

Le README racine contient une courte section **Guided setup**.

### Vérifications effectuées

Les contrôles suivants ont été exécutés sur le poste :

- `bun run install-all` : réussi ;
- `bun run check` : réussi, avec le typecheck, les tests et le check du worker ;
- `bunx nx run worker:semgrep` : réussi, zéro finding ;
- parsing des templates JSON et du frontmatter YAML : réussi ;
- rendu fictif des templates dans un répertoire temporaire : réussi ;
- `git diff --check` : réussi.

Ces contrôles valident la structure et le code existant, **pas le déploiement réel de la skill**.

## Ce qui est possible à automatiser

### GitHub App

Le flux de manifeste GitHub permet de préremplir le nom, les permissions, les événements et les URLs de l’app. Il permet ensuite d’échanger un code temporaire contre les valeurs retournées par GitHub, notamment :

- l’ID et le slug de l’app ;
- le `client_id` et le `client_secret` ;
- le PEM de la clé privée ;
- le `webhook_secret`.

Le manifeste peut donc supprimer une grande partie de la saisie manuelle. Les valeurs sensibles doivent rester dans un stockage local protégé ou dans le Secrets Manager, jamais dans le dépôt ou les logs.

### Mistral

`mistral apps deploy` peut déployer le worker depuis le commit poussé. Les templates fournis décrivent les appels pour :

- créer un webhook GitHub dans Mistral ;
- créer un trigger de type `start_workflow` ;
- binder les secrets workspace au deployment.

La forme de binding documentée dans les références du dépôt est `spec.secrets`. La liste envoyée lors d’un PATCH remplace les bindings existants : il faut donc lire et préserver la liste complète avant toute modification.

## Limites et points de friction

### 1. La création GitHub n’est pas entièrement silencieuse

La création et l’installation d’une GitHub App demandent une validation dans le navigateur. Un PAT ne permet pas de les effectuer discrètement à la place de l’utilisateur.

Le flux de manifeste nécessite aussi :

- un callback local avec un `state` aléatoire ;
- la vérification de ce `state` ;
- l’échange du code dans l’heure ;
- une installation explicite de l’app sur le compte et les dépôts choisis.

La skill actuelle décrit ce parcours, mais ne fournit pas encore un exécutable autonome et testé pour tout le callback. Elle reste donc un **guide pour l’agent**, pas un installeur clé en main.

### 2. Le secret du webhook crée une dépendance circulaire

GitHub génère le `webhook_secret` pendant le flux de manifeste ; le manifeste ne permet pas de choisir cette valeur à l’avance. Or Mistral doit utiliser exactement le même secret et fournir l’URL à laquelle GitHub doit envoyer les événements.

Le parcours décrit dans la skill utilise donc une URL temporaire, puis :

1. récupère le secret GitHub ;
2. crée le webhook Mistral avec ce secret ;
3. crée le trigger ;
4. remplace l’URL du webhook GitHub par l’URL Mistral ;
5. installe l’app et teste la chaîne.

Tant que cette dernière étape n’est pas faite, l’intégration n’est pas opérationnelle. Une application centrale hébergée par le mainteneur est une autre architecture possible, mais elle déplace la garde du PEM et du secret vers le backend du mainteneur.

### 3. `mistral.json` ne provisionne pas toute l’infrastructure

`mistral.json` décrit l’app, ses modules et la cible de déploiement. Il ne crée pas à lui seul :

- la GitHub App de review ;
- les secrets workspace ;
- le webhook Mistral ;
- le trigger ;
- les bindings du deployment.

L’idée de tout faire avec un seul `mistral.json` n’est donc pas confirmée par la documentation consultée. Les autres ressources nécessitent Studio, l’API Mistral ou des outils complémentaires.

### 4. Le partage du dépôt et la cible Mistral sont le problème central

Le `mistral.json` racine actuel contient un bloc `deployment` avec des identifiants d’organisation et de workspace. Ce fichier est inchangé dans les travaux présents dans cette PR, et ses valeurs n’ont pas été recopiées dans ce document.

La discussion a fait apparaître une contradiction :

- déplacer ou supprimer complètement le fichier racine casse le fonctionnement attendu par la CLI Mistral, qui lit ce fichier et construit le deployment à partir du commit poussé ;
- laisser le bloc `deployment` personnel dans le fichier partagé ne permet pas à chaque utilisateur de déployer proprement sur sa propre cible ;
- une simple copie dans `.setup/` ne résout pas le problème, car la CLI attend toujours le fichier à la racine.

La piste à étudier, **non implémentée et non validée à ce stade**, est de versionner un `mistral.json` portable contenant l’app et ses modules mais sans le bloc `deployment`. Chaque utilisateur pourrait alors créer sa propre cible dans son fork lors du premier déploiement, puis committer cette cible dans **son** fork. Il faut vérifier avec la CLI réelle le premier déploiement, la réutilisation au redéploiement et le comportement d’un arbre de travail propre avant de présenter cette piste comme une solution.

### 5. Les validations réelles restent à faire

La CLI `mistral` n’était pas installée sur le poste pendant la conception. Aucune GitHub App, aucun webhook, aucun trigger et aucun deployment réel n’ont été créés pour tester la skill.

Il reste donc à valider avec des comptes de test :

- l’installation et l’authentification des deux CLI ;
- le callback et l’échange du manifeste GitHub ;
- les permissions et les événements réellement acceptés ;
- les payloads et réponses des APIs Mistral dans le workspace cible ;
- la création et la réutilisation de la cible de deployment ;
- un événement GitHub de bout en bout jusqu’à la publication de la review.

## Options envisagées pendant la discussion

| Option | Décision | Raison |
| --- | --- | --- |
| Déplacer tout `mistral.json` dans `.setup/` | Abandonnée | La CLI attend le fichier à la racine et le deployment utilise le commit poussé. |
| Laisser le fichier actuel inchangé avec une copie locale | Insuffisante | Cela ne résout pas le partage de la cible personnelle. |
| Versionner une configuration portable sans `deployment` | Piste recommandée à valider | Elle pourrait permettre à chaque fork de créer sa propre cible. |
| Utiliser une GitHub App centrale | À arbitrer | Plus simple pour les installateurs, mais le mainteneur conserve les credentials sensibles. |
| Créer une GitHub App par utilisateur via manifeste | Choix du prototype | L’utilisateur reste propriétaire de son app, avec davantage d’étapes manuelles. |

## Fichiers inclus dans cette PR

- `.dockerignore` ;
- `.gitignore` ;
- `README.md` ;
- `.vibe/skills/setup/SKILL.md` et ses templates ;
- `docs/setup-limitations.md` (ce document).

`mistral.json`, les fichiers `.env`, les credentials et les réponses locales ne sont pas inclus.

## Prochaine décision utile

Avant de transformer le prototype en installeur partagé, il faut arbitrer le modèle de distribution :

1. **app centrale** gérée par le mainteneur ;
2. **app par utilisateur**, avec configuration portable et cible propre à chaque fork ;
3. ou une documentation d’installation manuelle assumée, sans promettre d’automatisation complète.

Le choix du modèle déterminera ce que la skill peut réellement automatiser et ce qu’elle doit laisser à l’utilisateur.
