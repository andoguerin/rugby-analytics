"""Effectif et codage individuel de Bidart, indépendants des séquences collectives."""
import json
import os
import re
import sys
from collections import Counter
from urllib.parse import urlparse

from PySide6.QtCore import Qt, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel,
    QComboBox, QDialog, QTableWidget, QTableWidgetItem, QDialogButtonBox,
    QMessageBox, QFileDialog, QLineEdit, QScrollArea, QAbstractItemView, QSizePolicy,
)

ACTIONS = [
    ('Contact', 'contact'), ('Ruck', 'ruck'), ('Passe', 'passe'),
    ('Jeu au pied', 'jeu_au_pied'),
    ('Plaquage réussi', 'plaquage_reussi'), ('Plaquage manqué', 'plaquage_manque'),
    ('Franchissement', 'franchissement'),
    ('En-avant', 'en_avant'), ('Carton blanc', 'carton_blanc'),
    ('Carton jaune', 'carton_jaune'), ('Carton rouge', 'carton_rouge'),
    ('Pénalité', 'penalite'),
]
KICKS = [('Pénalité', 'penalite', 3), ('Drop', 'drop', 3), ('Transfo', 'transformation', 2)]
LABELS = dict((key, label) for label, key in ACTIONS)
for label, key, _ in KICKS:
    LABELS[key + '_reussi'] = label + ' réussi'
    LABELS[key + '_manque'] = label + ' manqué'
LABELS.update(essai='Essai', remplacement='Remplacement')
PLAYER_COUNT = 22
STAT_KEYS = list(LABELS) + ['entrees', 'sorties', 'points', 'plaquages_pct', 'buteur_pct']
STAT_LABELS = dict(LABELS, entrees='Entrées', sorties='Sorties', points='Points',
                  plaquages_pct='Plaquages (%)', buteur_pct='Buteur (%)')
STAT_LABELS['penalite'] = 'Pénalités commises'

CODING_STYLE = '''
QWidget#analysisPage { background: #0b1423; }
QWidget#analysisPage QLabel { color: #dce6f5; font-family: "Segoe UI"; font-size: 11px; }
QWidget#codingCard { background: #111f32; border: 1px solid #2c3c54; border-radius: 12px; }
QWidget#analysisPage QPushButton {
    background: #1c2d44; color: #e4edf9; border: 1px solid #344860;
    border-radius: 6px; padding: 2px 3px; font-family: "Segoe UI"; font-size: 11px; font-weight: 600;
}
QWidget#analysisPage QPushButton:hover { background: #304561; border-color: #6ba6b9; }
QWidget#analysisPage QPushButton:pressed { background: #cddceb; }
QWidget#analysisPage QPushButton[tone="positive"] { background: #e6f5ef; color: #15664d; border-color: #bedfce; }
QWidget#analysisPage QPushButton[tone="negative"] { background: #fff0ef; color: #a54545; border-color: #eed2cf; }
QWidget#analysisPage QPushButton[tone="flow"] { background: #e9f0ff; color: #345ba5; border-color: #cbd9f4; }
QWidget#analysisPage QPushButton[tone="amber"] { background: #fff5df; color: #8a6212; border-color: #edddb9; }
QWidget#analysisPage QPushButton:checked { background: #117963; color: white; border-color: #117963; }
QWidget#analysisPage QPushButton#rosterEdit { background: #143b4d; color: #fff; border: none; }
QWidget#analysisPage QGroupBox { border: 1px solid #dce5ef; border-radius: 8px; margin-top: 12px; padding: 3px; color: #9fb3cf; font-weight: 600; font-size: 11px; }
QWidget#analysisPage QGroupBox::title { subcontrol-origin: margin; left: 9px; padding: 0 4px; }
QWidget#analysisPage QLabel#sectionTitle { color: #9fb3cf; font-size: 10px; font-weight: 700; }
QWidget#analysisPage QLabel#playerStatus { background: #e8f4ef; color: #15664d; border-radius: 6px; padding: 5px 8px; font-weight: 600; }
QWidget#analysisPage QLabel#feedback { color: #117963; font-size: 11px; }
QWidget#analysisPage QTabWidget::pane { background: #101b2c; border: 1px solid #2c3c54; border-radius: 8px; }
QWidget#analysisPage QTabBar::tab { background: #19293f; color: #a6bad6; padding: 5px 7px; border: none; font-size: 10px; }
QWidget#analysisPage QTabBar::tab:selected { background: #243e50; color: #78e2c7; }
QWidget#analysisPage QComboBox { background:#1c2d44; color:#e4edf9; border:1px solid #344860; border-radius:5px; padding:3px; }
QWidget#analysisPage QHeaderView::section { background:#22344e; color:#dce6f5; padding:4px; border:0; }
QWidget#analysisPage QTableWidget { border: none; background: #142238; color: #dce6f5; gridline-color: #2b3b53; }
'''


def resource_path(name):
    return os.path.join(getattr(sys, '_MEIPASS', os.path.dirname(__file__)), name)


def roster_from_ffr(data):
    players = data.get('players', data.get('data', [])) if isinstance(data, dict) else data
    if not isinstance(players, list):
        raise ValueError('La feuille doit contenir une liste de joueurs.')
    result = {}
    for p in players:
        if 'bidart' not in str((p.get('competitionEquipeId') or {}).get('nomEdito', '')).lower():
            continue
        try:
            number = int(p.get('numero'))
        except (ValueError, TypeError):
            continue
        if not 1 <= number <= PLAYER_COUNT:
            continue
        person = p.get('personneId') or {}
        name = ' '.join(str(person.get(k) or '').strip() for k in ('prenom', 'nom')).strip()
        if number in result:
            raise ValueError(f'Plusieurs joueurs de Bidart portent le n° {number} dans cette feuille.')
        result[number] = name
    if not result:
        raise ValueError('Aucun joueur de Bidart avec un numéro exploitable dans cette feuille.')
    return result


def match_id(text):
    text = text.strip()
    if re.fullmatch(r'\d+', text):
        return int(text)
    url = urlparse(text)
    if url.scheme != 'https' or url.hostname != 'monclubhouse.ffr.fr':
        raise ValueError('Colle le lien HTTPS de la rencontre Mon Club House ou son numéro.')
    found = re.search(r'/(?:rencontres?|matchs?)/[^?#]*?(\d+)(?:/|$)', url.path)
    if not found:
        raise ValueError('Ce lien ne contient pas de numéro de rencontre. Utilise le numéro du match.')
    return int(found.group(1))


class PlayerButton(QPushButton):
    """Keep the start of a long name visible when the panel gets narrower."""
    def __init__(self, number):
        super().__init__(str(number))
        self.number = number
        self.player_name = ''

    def set_player_name(self, name):
        self.player_name = name
        self.update_caption()

    def update_caption(self):
        label = self.fontMetrics().elidedText(self.player_name, Qt.ElideRight, max(15, self.width() - 12))
        self.setText(str(self.number) + ('\n' + label if label else ''))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_caption()


class RosterDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle('Effectif de Bidart — ce match')
        self.resize(690, 750)
        self.source = owner.roster_source
        self.network = QNetworkAccessManager(self)
        self.pending_reply = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Associe chaque numéro au joueur de Bidart pour ce match.'))
        self.side = QComboBox()
        self.side.addItem('Bidart à domicile — ' + owner.home_team, 'home')
        self.side.addItem('Bidart à l’extérieur — ' + owner.away_team, 'away')
        self.side.setCurrentIndex(0 if owner.bidart_side() != 'away' else 1)
        if any('bidart' in team.lower() for team in (owner.home_team, owner.away_team)):
            self.side.setEnabled(False)
        layout.addWidget(self.side)
        self.saved = QComboBox()
        self.saved.addItem('Hors connexion : feuilles déjà récupérées…', None)
        try:
            with open(resource_path('bidart_rosters.json'), encoding='utf-8') as f:
                cached = json.load(f)
            for entry in cached:
                self.saved.addItem(entry['label'], entry)
        except (OSError, ValueError):
            pass
        self.saved.activated.connect(self.use_cached)
        layout.addWidget(self.saved)
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText('Lien Mon Club House ou numéro du match')
        self.fetch = QPushButton('Récupérer en ligne')
        self.fetch.clicked.connect(self.fetch_roster)
        row.addWidget(self.url)
        row.addWidget(self.fetch)
        layout.addLayout(row)
        self.status = QLabel('Colle le lien ou le numéro du match pour récupérer directement les joueurs de Bidart depuis Mon Club House. Vérifie la composition avant de l’enregistrer.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(PLAYER_COUNT, 2)
        self.table.setHorizontalHeaderLabels(['N°', 'Prénom et nom'])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        for i in range(PLAYER_COUNT):
            item = QTableWidgetItem(str(i + 1))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, item)
            self.table.setItem(i, 1, QTableWidgetItem(owner.bidart_roster.get(str(i + 1), '')))
        layout.addWidget(self.table)
        self.local_import = QPushButton('Importer une feuille JSON / CSV')
        self.local_import.clicked.connect(self.import_file)
        layout.addWidget(self.local_import)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def use_cached(self):
        entry = self.saved.currentData()
        if entry:
            self.populate({int(k): v for k, v in entry['roster'].items()}, entry['label'])

    def populate(self, roster, source):
        # Preview only: applying to the match requires Save.
        roster = {n: name for n, name in roster.items() if 1 <= n <= PLAYER_COUNT}
        for i in range(PLAYER_COUNT):
            self.table.item(i, 1).setText(roster.get(i + 1, ''))
        self.source = source
        missing = sum(not name for name in roster.values())
        self.status.setText(f'{source}\n{len(roster)} joueurs récupérés ; {missing} noms à compléter. Vérifie la feuille avant d’enregistrer.')

    def fetch_roster(self):
        if self.pending_reply is not None:
            return
        try:
            ident = match_id(self.url.text())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        request = QNetworkRequest(QUrl(f'https://api-web.monclubhouse.ffr.fr/monclub/match/{ident}/composition-joueurs'))
        request.setRawHeader(b'Accept', b'application/json')
        request.setRawHeader(b'User-Agent', b'RugbyAnalytics/1.0')
        request.setTransferTimeout(15000)
        self.set_fetch_busy(True)
        self.status.setText(f'Récupération en ligne de la composition du match {ident}…')
        reply = self.network.get(request)
        self.pending_reply = reply
        reply.finished.connect(lambda: self.online_finished(reply, ident))

    def set_fetch_busy(self, busy):
        for widget in (self.fetch, self.url, self.saved, self.table, self.local_import):
            widget.setEnabled(not busy)
        self.buttons.button(QDialogButtonBox.Save).setEnabled(not busy)

    def online_finished(self, reply, ident):
        if reply is not self.pending_reply:
            return
        self.pending_reply = None
        self.set_fetch_busy(False)
        try:
            if reply.error() != QNetworkReply.NoError:
                raise ValueError('La composition est indisponible ou la connexion a échoué.')
            players = json.loads(bytes(reply.readAll()).decode('utf-8'))
            roster = roster_from_ffr(players)
            raw_players = players if isinstance(players, list) else players.get('players', players.get('data', []))
            teams = list(dict.fromkeys((p.get('competitionEquipeId') or {}).get('nomEdito', '') for p in raw_players))
            source = f'Mon Club House en ligne · match {ident} · ' + ' / '.join(t for t in teams if t)
            self.populate(roster, source)
            outside = []
            for player in raw_players:
                if 'bidart' not in str((player.get('competitionEquipeId') or {}).get('nomEdito', '')).lower():
                    continue
                try:
                    number = int(player.get('numero'))
                except (TypeError, ValueError):
                    number = None
                if number is None or not 1 <= number <= PLAYER_COUNT:
                    person = player.get('personneId') or {}
                    name = ' '.join(str(person.get(k) or '') for k in ('prenom', 'nom')).strip()
                    outside.append(f"n° {number if number is not None else '?'} : {name or 'nom non publié'}")
            if outside:
                self.status.setText(self.status.text() + '\nHors des cases 1–22 : ' + ' ; '.join(outside) + '. Vérifie les numéros avant de compléter la saisie.')
            self.saved.setCurrentIndex(0)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            self.status.setText(f'{exc}\nLa saisie actuelle est conservée. Tu peux réessayer, choisir une feuille hors connexion ou saisir les noms.')
        finally:
            reply.deleteLater()

    def cancel_fetch(self):
        if self.pending_reply is not None:
            reply = self.pending_reply
            self.pending_reply = None
            reply.abort()
            reply.deleteLater()

    def reject(self):
        self.cancel_fetch()
        super().reject()

    def closeEvent(self, event):
        self.cancel_fetch()
        super().closeEvent(event)

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Feuille de Bidart', '', 'Feuille (*.json *.csv)')
        if not path:
            return
        try:
            with open(path, encoding='utf-8-sig', newline='') as f:
                if path.lower().endswith('.json'):
                    roster = roster_from_ffr(json.load(f))
                else:
                    import csv
                    text = f.read()
                    dialect = csv.Sniffer().sniff(text, delimiters=';,\t')
                    rows = list(csv.reader(text.splitlines(), dialect))
                    roster = {}
                    for index, row in enumerate(rows):
                        if not row or not any(cell.strip() for cell in row):
                            continue
                        if index == 0 and not row[0].strip().isdigit():
                            continue
                        number = int(row[0])
                        if not 1 <= number <= PLAYER_COUNT or len(row) < 2 or number in roster:
                            raise ValueError('CSV : numéros uniques de 1 à 22, puis prénom et nom.')
                        roster[number] = ' '.join(row[1:]).strip()
                    if not roster:
                        raise ValueError('Aucun joueur dans ce CSV.')
            self.populate(roster, os.path.basename(path))
        except Exception as exc:
            QMessageBox.warning(self, 'Import', str(exc))

class IndividualMixin:
    def init_individual(self):
        self.bidart_roster = {}
        self.individual_events = []
        self.bidart_team_override = None
        self.roster_source = ''
        self.selected_player = None

    def bidart_side(self):
        for key, name in [('home', self.home_team), ('away', self.away_team)]:
            if 'bidart' in name.lower():
                return key
        return self.bidart_team_override

    def player_text(self, number):
        name = self.bidart_roster.get(str(number), '').strip()
        return f'{number} · {name}' if name else f'{number} · Nom à compléter'

    def build_individual_panel(self, collective_box=None, footer=None):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        head = QHBoxLayout()
        title = QLabel('BIDART  /  22 JOUEURS')
        title.setObjectName('sectionTitle')
        head.addWidget(title)
        head.addStretch()
        edit = QPushButton('Effectif · Mon Club House')
        edit.setObjectName('rosterEdit')
        edit.clicked.connect(self.edit_roster)
        head.addWidget(edit)
        layout.addLayout(head)
        self.player_status = QLabel('Sélectionne un joueur de Bidart, puis une action.')
        self.player_status.setObjectName('playerStatus')
        self.player_status.setFixedHeight(20)
        self.player_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.player_status)
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self.player_buttons = {}
        for number in range(1, PLAYER_COUNT + 1):
            button = PlayerButton(number)
            button.setCheckable(True)
            button.setFixedHeight(30)
            button.setMinimumWidth(40)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            button.clicked.connect(lambda checked=False, n=number: self.select_player(n))
            grid.addWidget(button, (number - 1) // 8, (number - 1) % 8)
            self.player_buttons[number] = button
        layout.addWidget(content)
        if collective_box is not None:
            layout.addWidget(collective_box)
        title = QLabel('ACTIONS DU JOUEUR')
        title.setObjectName('sectionTitle')
        layout.addWidget(title)
        actions = QGridLayout()
        actions.setSpacing(4)
        self.individual_action_buttons = {}
        for i, (label, key) in enumerate(ACTIONS):
            button = QPushButton(label)
            button.setFixedHeight(24)
            tone = 'flow' if key in ('contact', 'ruck', 'passe') else 'negative' if key in ('plaquage_manque', 'en_avant', 'carton_rouge', 'penalite') else 'amber' if key == 'carton_jaune' else 'positive' if key == 'plaquage_reussi' else 'neutral'
            button.setProperty('tone', tone)
            button.clicked.connect(lambda checked=False, k=key: self.record_individual(k))
            actions.addWidget(button, i // 4, i % 4)
            self.individual_action_buttons[key] = button
        sub = QPushButton('Remplacement')
        sub.setFixedHeight(24)
        sub.clicked.connect(self.record_substitution)
        layout.addLayout(actions)
        title = QLabel('BUTEUR  /  RÉUSSI OU MANQUÉ')
        title.setObjectName('sectionTitle')
        layout.addWidget(title)
        kicks = QGridLayout()
        kicks.setSpacing(4)
        for i, (label, key, pts) in enumerate(KICKS):
            for j, success in enumerate((True, False)):
                button = QPushButton(label + (' OK' if success else ' ×'))
                button.setToolTip(label + (' réussi' if success else ' manqué'))
                button.setFixedHeight(24)
                button.setProperty('tone', 'positive' if success else 'negative')
                button.clicked.connect(lambda checked=False, k=key, p=pts, s=success: self.record_kick(k, p, s))
                kicks.addWidget(button, 0, i * 2 + j)
        layout.addLayout(kicks)
        if footer is not None:
            footer.insertWidget(0, sub)
            layout.addLayout(footer)
        else:
            layout.addWidget(sub)
        self.individual_feedback = QLabel('')
        self.individual_feedback.setObjectName('feedback')
        self.individual_feedback.setFixedHeight(16)
        self.individual_feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.individual_feedback)
        layout.addStretch()
        return page

    def select_player(self, number):
        if number not in range(1, PLAYER_COUNT + 1):
            return
        self.selected_player = number
        self.refresh_player_selection()

    def edit_roster(self):
        dialog = RosterDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.bidart_roster = {str(i + 1): dialog.table.item(i, 1).text().strip() for i in range(PLAYER_COUNT)}
        self.bidart_team_override = dialog.side.currentData()
        self.roster_source = dialog.source
        # Keep names consistent when correcting an already coded shirt number.
        undo_events = [value for kind, value in self.undo_stack if isinstance(value, dict)]
        for ev in self.individual_events + self.score_events + self.events + undo_events:
            if ev.get('player_number') and ev.get('team') == self.bidart_side():
                ev['player_name'] = self.bidart_roster.get(str(ev['player_number']), '')
            if ev.get('player_in_number') and ev.get('team') == self.bidart_side():
                ev['player_in_name'] = self.bidart_roster.get(str(ev['player_in_number']), '')
        self.refresh_all()
        self.autosave_session()

    def require_player(self):
        if not self.bidart_side():
            QMessageBox.information(self, 'Bidart', 'Indique dans « Effectif » si Bidart joue à domicile ou à l’extérieur.')
            return False
        if self.selected_player not in range(1, PLAYER_COUNT + 1):
            QMessageBox.information(self, 'Joueur', 'Sélectionne le numéro du joueur dans le panneau de codage.')
            return False
        return True

    def individual_metadata(self):
        return {'player_number': self.selected_player,
                'player_name': self.bidart_roster.get(str(self.selected_player), '')}

    def advance_player_selection(self, action):
        if action == 'ruck':
            self.selected_player = 9
        elif action != 'contact':
            self.selected_player = None

    def record_individual(self, action, extra=None):
        if not self.require_player():
            return
        if action == 'penalite':
            self.add_event_for_team('penalite', self.bidart_side())
            return
        team = self.bidart_side()
        self.ensure_zone_tracking()
        if action == 'jeu_au_pied' and self.current_sequence_start_frame is None:
            self.start_possession(team)
        ev = dict(time_mmss=self.current_time_mmss(), event=action, team=team,
                  team_name=self.display_team(team), zone_view=self.last_zone,
                  zone_team=self.zone_for_team(team, self.last_zone, self.current_time_sec()),
                  **self.individual_metadata())
        ev.update(extra or {})
        self.individual_events.append(ev)
        self.undo_stack.append(('individual', ev))
        self.individual_feedback.setText(ev['time_mmss'] + ' · ' + self.player_text(ev['player_number']) + ' · ' + LABELS[action])
        self.individual_feedback.setToolTip(self.individual_feedback.text())
        self.advance_player_selection(action)
        self.refresh_all()
        self.autosave_session()

    def record_kick(self, key, points, success):
        if not self.require_player():
            return
        if success:
            self.add_score_for_team(points, self.bidart_side(), score_kind=key)
        else:
            self.record_individual(key + '_manque')

    def record_try(self):
        if self.require_player():
            self.add_score_for_team(5, self.bidart_side())

    def attribute_existing_score(self, item):
        if not self.require_player():
            return
        ev = self.score_events[item.row()]
        if ev.get('team') != self.bidart_side():
            QMessageBox.information(self, 'Score', 'L’attribution individuelle concerne uniquement les points de Bidart.')
            return
        reply = QMessageBox.question(self, 'Attribuer le score',
                                     f"Attribuer les {ev.get('points', 0)} points à {ev.get('time_mmss')} au joueur {self.player_text(self.selected_player)} ?")
        if reply != QMessageBox.Yes:
            return
        before = dict(ev)
        ev.update(self.individual_metadata())
        for kind, value in self.undo_stack:
            if kind == 'score' and value == before:
                value.update(self.individual_metadata())
        self.refresh_all()
        self.autosave_session()

    def record_substitution(self):
        if not self.require_player():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Remplacement Bidart')
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('Sortant : ' + self.player_text(self.selected_player)))
        entrant = QComboBox()
        for number in range(1, PLAYER_COUNT + 1):
            if number != self.selected_player:
                entrant.addItem(self.player_text(number), number)
        layout.addWidget(QLabel('Joueur entrant'))
        layout.addWidget(entrant)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            number = entrant.currentData()
            self.record_individual('remplacement', {'player_in_number': number,
                                                   'player_in_name': self.bidart_roster.get(str(number), '')})

    def individual_rows(self, filtered=False):
        rows = []
        penalties = [ev for ev in self.events if ev.get('event') == 'penalite' and ev.get('penalty_basis') == 'committed']
        for ev in self.individual_events + self.score_events + penalties:
            if ev.get('team') != self.bidart_side() or not ev.get('player_number'):
                continue
            if filtered and self.stats_period != 'match':
                halftime = self.get_halftime_sec()
                minute, second = (int(x) for x in ev.get('time_mmss', '00:00').split(':'))
                timestamp = minute * 60 + second
                if halftime is not None:
                    if self.stats_period == 'mt1' and timestamp > halftime:
                        continue
                    if self.stats_period == 'mt2' and timestamp <= halftime:
                        continue
            row = dict(ev)
            if 'points' in row:
                kind = row.get('score_kind') or {5: 'essai', 3: 'penalite', 2: 'transformation'}.get(row['points'], '')
                row['event'] = kind if kind == 'essai' else kind + '_reussi'
            rows.append(row)
        return sorted(rows, key=lambda ev: tuple(int(x) for x in ev['time_mmss'].split(':')))

    def individual_stats(self, filtered=False):
        counters = {n: Counter() for n in range(1, PLAYER_COUNT + 1)}
        for ev in self.individual_rows(filtered):
            number = int(ev['player_number'])
            count = counters.setdefault(number, Counter())
            count[ev['event']] += 1
            count['points'] += int(ev.get('points', 0))
            if ev['event'] == 'remplacement':
                count['sorties'] += 1
                counters.setdefault(int(ev['player_in_number']), Counter())['entrees'] += 1
        result = []
        for n, count in sorted(counters.items()):
            if n > PLAYER_COUNT:
                continue
            tackles = count['plaquage_reussi'] + count['plaquage_manque']
            good = sum(count[k + '_reussi'] for _, k, _ in KICKS)
            attempts = good + sum(count[k + '_manque'] for _, k, _ in KICKS)
            row = {'N°': n, 'Joueur': self.bidart_roster.get(str(n), '')}
            row.update({STAT_LABELS[k]: count[k] for k in STAT_KEYS})
            row['Plaquages (%)'] = round(100 * count['plaquage_reussi'] / tackles, 1) if tackles else ''
            row['Buteur (%)'] = round(100 * good / attempts, 1) if attempts else ''
            result.append(row)
        return result

    def refresh_player_selection(self):
        if not hasattr(self, 'player_buttons'):
            return
        self.player_status.setText('Bidart · ' + (self.player_text(self.selected_player) if self.selected_player else 'Sélectionne un numéro'))
        self.player_status.setToolTip(self.player_status.text())
        for number, button in self.player_buttons.items():
            name = self.bidart_roster.get(str(number), '')
            short = name.split()[-1] if name else ''
            button.set_player_name(short)
            button.setToolTip(self.player_text(number))
            button.setChecked(number == self.selected_player)

    def refresh_individual(self):
        self.refresh_player_selection()
        if hasattr(self, 'individual_table'):
            rows = self.individual_rows()
            display = [dict(ev, action=LABELS.get(ev['event'], ev['event'])) for ev in rows]
            self.fill_table(self.individual_table, display,
                            ['time_mmss', 'player_number', 'player_name', 'action', 'player_in_number', 'player_in_name'])
            self.individual_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.refresh_individual_stats()

    def refresh_individual_stats(self):
        if hasattr(self, 'individual_stats_table'):
            rows = self.individual_stats(filtered=True)
            self.fill_table(self.individual_stats_table, rows, list(rows[0]) if rows else ['N°', 'Joueur'])
            self.individual_stats_table.setEditTriggers(QAbstractItemView.NoEditTriggers)

    def individual_session_data(self):
        return dict(bidart_roster=self.bidart_roster, bidart_team_override=self.bidart_team_override,
                    roster_source=self.roster_source, individual_events=self.individual_events)

    def load_individual(self, data):
        self.bidart_roster = data.get('bidart_roster', {})
        self.bidart_team_override = data.get('bidart_team_override')
        self.individual_events = data.get('individual_events', [])
        self.roster_source = data.get('roster_source', '')
        self.selected_player = None
