# RugbyAnalytics

Application Windows de codage vidéo et d'analyse de matchs de rugby, écrite en Python avec PySide6 et OpenCV.

## Code

| Fichier | Rôle |
| --- | --- |
| `rugby_analysis_pyside_6_mvp.py` | Interface principale, vidéo, statistiques et exports |
| `individual.py` | Joueurs, effectifs et actions individuelles |
| `action_history.py` | Historique et modification des actions |
| `RugbyAnalytics.spec` | Construction de l'exécutable avec PyInstaller |

Le dépôt reste dans le dossier `analyse_rugby` pour préserver les chemins existants. Nom de projet : **rugby-analytics**.

## Installation sur un autre poste

Base actuelle : Python 3.10.11. Les versions des dépendances directes correspondent à l'environnement local existant ; ce fichier n'est pas un verrouillage de toutes les dépendances transitives.

```powershell
py -3.10 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item bidart_rosters.example.json bidart_rosters.json
.\venv\Scripts\python.exe rugby_analysis_pyside_6_mvp.py
```

Ne pas remplacer un `bidart_rosters.json` existant : il contient les effectifs locaux. L'exemple est une liste vide, sans données de joueurs. Pour l'import YouTube, les outils externes yt-dlp, FFmpeg et éventuellement Deno sont distincts des dépendances Python ; consulter leur installation sur le poste.

## Poste actuel

Le raccourci **Lancer RugbyAnalytics** ouvre l'exécutable. **Lancer la version Python** exécute le code modifiable avec le même dossier de données. Ne pas modifier le même match avec deux instances à la fois. Le répertoire de travail détermine où sont créés `rugby_app_data` et `videos_importees`.

Modifier le Python ne modifie pas automatiquement l'exécutable. Pour construire une version séparée depuis la racine du dépôt :

```powershell
.\venv\Scripts\python.exe -m PyInstaller --noconfirm --workpath build --distpath dist-developpement RugbyAnalytics.spec
```

## Données et versions

Vidéos, JSON de matchs, effectifs réels, environnement Python, exécutables et résultats sont ignorés par Git. Ils restent sur le disque. Le code et les ressources de compilation sont suivis. Voir [le guide Git](docs/git-workflow.md).
