# Utiliser Git au quotidien

Git conserve des versions du code. Les vidéos et données locales ne sont pas sauvegardées par Git.

Depuis le terminal du dépôt :

```powershell
git status
git diff
git add chemin/du/fichier
git diff --cached
git commit -m "Décrire la modification"
git log --oneline
```

Un commit est un point de sauvegarde local. Avant de le créer, vérifier les fichiers ajoutés et les modifications. Pour un essai important : `git switch -c nom-de-la-modification`. Revenir sur `main` après avoir enregistré les changements.

Le dépôt est relié à un dépôt GitHub **privé**, nommé `origin`. Après un commit, `git push` envoie la nouvelle version sur GitHub ; enregistrer un fichier ou faire un commit seul ne l'envoie pas. `git status -sb` permet de vérifier la branche et son avance éventuelle. Les vidéos et données ignorées nécessitent toujours une sauvegarde séparée.

Ne pas forcer l'ajout des fichiers ignorés : matchs réels, noms de joueurs, vidéos, secrets et poids de modèles restent hors du dépôt. Dans les notebooks, effacer les sorties contenant des données personnelles avant un commit.
