# RugbyAnalytics

*[Version française](README.fr.md)*

A desktop application for **video coding and match analysis in rugby**, written in Python (PySide6 + OpenCV). I built it to code full matches for an amateur club: tag events on the video, track possession and territory, and turn the coding into team and player statistics that coaches can use.

It is also the data source for my [computer vision project](https://github.com/andoguerin/rugby-computer-vision): the timestamped events coded here are used to find training examples for automatic phase recognition.

## Features

**Video coding**
- Local video playback with frame-by-frame navigation and keyboard shortcuts
- YouTube import (via yt-dlp and FFmpeg) for matches published online
- Team events for both sides: lineouts (won / obtained / lost), scrums, mauls, penalties by type, turnovers, scoring (try, penalty, conversion)
- Live possession tracking (home / away) and territory tracking by pitch zone (A / Z / E / R shortcuts)
- Individual coding for the club's own players, with rosters and substitutions: contacts, rucks, passes, kicks, tackles made / missed, line breaks, knock-ons, cards, penalties
- Action history with editing, so coding mistakes can be fixed after the fact

**Analysis dashboards**
- Overview: possession time, penalties conceded, turnovers won, possession and territory share
- Clickable event timeline (click an event to jump to that moment in the video) and score evolution
- Territory / 22 m dashboard
- Game sequences: total vs. effective playing time, ratio, average and longest sequence, sequence length distribution, phases before tries

**Export**
- Excel export (openpyxl) of team events, possessions, zones and individual actions for further analysis

**Distribution**
- Packaged as a standalone Windows executable with PyInstaller, so staff can use it without installing Python

## Code

| File | Role |
| --- | --- |
| `rugby_analysis_pyside_6_mvp.py` | Main window, video player, event coding, dashboards (custom-painted charts) and exports |
| `individual.py` | Rosters, substitutions and individual player actions |
| `action_history.py` | Action history and editing |
| `RugbyAnalytics.spec` | PyInstaller build |

About 4,500 lines of Python.

## Stack

Python 3.10 · PySide6 (Qt) · OpenCV · openpyxl · yt-dlp / FFmpeg · PyInstaller · Git

## Running it

```powershell
py -3.10 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item bidart_rosters.example.json bidart_rosters.json
.\venv\Scripts\python.exe rugby_analysis_pyside_6_mvp.py
```

Videos, match files, real rosters and builds are kept out of Git. The roster example is an empty list, with no player data. The interface is in French.

---

The same workflow applies to football: an analyst-facing tool that turns video into structured, timestamped event data, with team and individual metrics built on top of it.
