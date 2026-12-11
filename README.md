# Chips Quiz — version Internet

Le jeu comporte trois pages synchronisées sur le serveur : `/joueur` (également accessible depuis `/`), `/organisateur` (protégée par authentification HTTP Basic), `/projection` (publique).

## Déploiement gratuit sur Render
1. Créer un dépôt GitHub privé dédié et téléverser le contenu de ce dossier à la racine du dépôt. Ne pas téléverser un ZIP seul.
2. Dans Render, créer un Blueprint à partir de ce dépôt, ou créer un Web Service Python en utilisant les paramètres de `render.yaml`.
3. En mode Web Service manuel, définir `ADMIN_PASSWORD` avec un mot de passe aléatoire d'au moins 16 caractères. Le Blueprint génère automatiquement ce secret, consultable dans Environment. Ne pas le publier dans GitHub.
4. Après le déploiement, ouvrir l'adresse HTTPS du service suivie de `/organisateur`. Identifiant : `admin`, mot de passe : la valeur d'ADMIN_PASSWORD. Ouvrir la projection à partir de l'interface et scanner le QR code depuis les téléphones. Le lien public provient de RENDER_EXTERNAL_URL (ou de PUBLIC_URL si défini, sans slash final).
5. Préparer les goûts peu avant la dégustation. L'offre gratuite peut mettre le service en veille après 15 minutes sans trafic et perdre les données lors d'une veille, d'un redémarrage ou d'un redéploiement. Garder la page organisateur ouverte pendant la partie, et ne pas redéployer en cours de jeu. Aucun stockage durable n'est configuré.

Une seule partie simultanée. Le lien joueur est public : ne le diffuser qu'aux invités. Les pseudos et scores sont visibles publiquement, ne pas utiliser de données personnelles. Le mot de passe n'est nécessaire que pour l'organisateur. Utiliser exclusivement HTTPS en ligne.
