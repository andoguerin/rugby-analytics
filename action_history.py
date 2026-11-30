"""Compact chronological action browser. Clicking never changes match data."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QPushButton, QListWidget, QListWidgetItem, QListView, QStyledItemDelegate, QStyle,
    QDialog, QFormLayout, QDialogButtonBox, QMessageBox)
from individual import ACTIONS, KICKS, LABELS


class ActionEditor(QDialog):
    """Edit a draft only. The owner commits it once the dialog is accepted."""
    def __init__(self, owner, source, event):
        super().__init__(owner)
        self.owner, self.source, self.original = owner, source, dict(event)
        self.setWindowTitle('Modifier cette action')
        self.setMinimumWidth(440)
        self.setStyleSheet('''QDialog { background:#111f32; }
            QLabel { color:#e4edf9; }
            QComboBox, QPushButton { background:#20334c; color:#ffffff;
                padding:7px; border:1px solid #536982; border-radius:5px; }
            QComboBox:disabled { background:#172438; color:#8293a8; border-color:#2b3b50; }
            QComboBox QAbstractItemView { background:#20334c; color:#ffffff; }''')
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Modifier l’action à ' + event.get('time_mmss', '00:00')))
        form = QFormLayout(); layout.addLayout(form)
        self.action = QComboBox()
        choices = [('collectif', k, label) for k, label in (
            ('touche_gagnee','Touche réussie'), ('touche_perdue','Touche perdue'),
            ('touche_obtenue','Touche obtenue'), ('melee','Mêlée'), ('maul','Maul'),
            ('penalite','Faute / pénalité commise'))]
        choices += [('joueur', key, label) for label, key in ACTIONS if key != 'penalite']
        choices += [('joueur','remplacement','Remplacement'), ('score','essai','Essai (+5)')]
        for label, key, points in KICKS:
            choices += [('score',key,f'{label} réussie (+{points})'),
                        ('joueur',key+'_manque',label+' manquée')]
        key = event.get('event') if source != 'score' else event.get('score_kind') or {5:'essai',3:'penalite',2:'transformation'}.get(event.get('points'),'score')
        if key == 'mi_temps':
            choices = [('collectif','mi_temps','Mi-temps')]
        if (source,key) not in [(s,k) for s,k,_ in choices]:
            choices.append((source,key,LABELS.get(key,key or 'Action')))
        for s,k,label in choices: self.action.addItem(label,s+':'+k)
        self.action.setCurrentIndex(self.action.findData(source+':'+key))
        form.addRow('Action / résultat',self.action)
        self.team = QComboBox()
        for side in ('home','away'): self.team.addItem(owner.display_team(side),side)
        team = owner.penalty_offender(event) if source == 'collectif' and key == 'penalite' else event.get('team')
        self.team.setCurrentIndex(max(0,self.team.findData(team)))
        form.addRow('Équipe',self.team)
        self.player = QComboBox(); self.entrant = QComboBox()
        self.player.addItem('Action collective / sans joueur',None)
        self.entrant.addItem('Sélectionner un entrant',None)
        for n in range(1,23):
            for combo in (self.player,self.entrant): combo.addItem(owner.player_text(n),n)
        for combo,field in ((self.player,'player_number'),(self.entrant,'player_in_number')):
            combo.setCurrentIndex(max(0,combo.findData(event.get(field))))
        form.addRow('Joueur Bidart',self.player)
        form.addRow('Entrant (remplacement)',self.entrant)
        self.zone = QComboBox()
        self.zone.addItem('Non précisée','')
        for z,label in [('A','0–22 m'),('Z','22–50 m'),('E','50 m–22 m adverses'),('R','22 m adverses–en-but')]:
            self.zone.addItem(label,z)
        self.zone.setCurrentIndex(max(0,self.zone.findData(event.get('zone_team',''))))
        form.addRow('Zone de l’action (équipe)',self.zone)
        self.penalty = QComboBox()
        for label in ('À préciser','Discipline','Ruck','Maul','Plaquage','Hors-jeu'):
            self.penalty.addItem(label)
        penalty = event.get('penalty_type') or 'À préciser'
        if self.penalty.findText(penalty)<0:self.penalty.addItem(penalty)
        self.penalty.setCurrentText(penalty)
        form.addRow('Type de faute',self.penalty)
        note = QLabel('La zone corrige cette action uniquement, pas les intervalles de terrain.\nL’heure de l’action est conservée.')
        note.setWordWrap(True); layout.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText('Enregistrer la correction')
        self.buttons.button(QDialogButtonBox.Cancel).setText('Annuler')
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.action.currentIndexChanged.connect(self.sync_fields)
        self.team.currentIndexChanged.connect(self.sync_fields)
        self.sync_fields()

    def sync_fields(self, *_):
        source, key = self.action.currentData().split(':',1)
        half = key == 'mi_temps'
        bidart = self.team.currentData() == self.owner.bidart_side()
        self.team.setEnabled(not half)
        self.zone.setEnabled(not half)
        self.player.setEnabled(bidart and not half)
        self.entrant.setEnabled(bidart and key == 'remplacement')
        self.penalty.setEnabled(source == 'collectif' and key == 'penalite')

    def value(self):
        source, key = self.action.currentData().split(':',1)
        ev = dict(self.original)
        if key == 'mi_temps': return source, ev
        team = self.team.currentData()
        number = self.player.currentData() if team == self.owner.bidart_side() else None
        if source == 'joueur' and (team != self.owner.bidart_side() or number is None):
            raise ValueError('Sélectionne un joueur de Bidart pour cette action individuelle.')
        if key == 'remplacement' and (not self.entrant.currentData() or self.entrant.currentData() == number):
            raise ValueError('Sélectionne un entrant différent du joueur sortant.')
        for field in ('event','score_kind','points','score_home','score_away','player_number','player_name',
                      'player_in_number','player_in_name','penalty_type','penalty_basis','possession_team_at_fault'):
            ev.pop(field,None)
        ev.update(team=team,team_name=self.owner.display_team(team),zone_team=self.zone.currentData())
        minutes,seconds = map(int,ev['time_mmss'].split(':'))
        ev['zone_view'] = next((z for z in 'AZER' if self.owner.zone_for_team(team,z,minutes*60+seconds)==ev['zone_team']),'')
        if number:
            name = self.owner.bidart_roster.get(str(number),'')
            if not name and number == self.original.get('player_number'):
                name = self.original.get('player_name','')
            ev.update(player_number=number,player_name=name)
        if source == 'score':
            ev.update(score_kind=key,points={'essai':5,'penalite':3,'drop':3,'transformation':2}.get(key,self.original.get('points',0)))
        else:
            ev['event']=key
        if source == 'collectif' and key == 'penalite':
            ev.update(penalty_type=self.penalty.currentText(),penalty_basis='committed')
            if self.original.get('event') == 'penalite':
                if 'possession_team_at_fault' in self.original:
                    ev['possession_team_at_fault'] = self.original['possession_team_at_fault']
        if key == 'remplacement':
            entrant=self.entrant.currentData()
            ev.update(player_in_number=entrant,player_in_name=self.owner.bidart_roster.get(str(entrant),''))
        return source,ev

    def accept(self):
        try: self.value()
        except ValueError as error:
            QMessageBox.information(self,'Modifier cette action',str(error)); return
        super().accept()


class ActionCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(180, 94)

    def paint(self, painter, option, index):
        row = index.data(Qt.UserRole)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(QPen(QColor('#64d6ba' if selected else '#33435c'), 2 if selected else 1))
        painter.setBrush(QColor('#203f4e' if selected else '#172438'))
        painter.drawRoundedRect(rect, 8, 8)
        left, top = rect.x()+10, rect.y()+7
        painter.setFont(QFont('Segoe UI', 9, QFont.Bold))
        painter.setPen(QColor('#70dfc5'))
        painter.drawText(left, top+13, row['time'])
        painter.setPen(QColor('#f3f7ff'))
        painter.drawText(left, top+33, painter.fontMetrics().elidedText(row['label'], Qt.ElideRight, rect.width()-20))
        painter.setFont(QFont('Segoe UI', 8))
        painter.setPen(QColor('#c4d0e2'))
        painter.drawText(left, top+51, painter.fontMetrics().elidedText(row['detail'], Qt.ElideRight, rect.width()-20))
        painter.setPen(QColor('#91a5c1'))
        painter.drawText(left, top+69, painter.fontMetrics().elidedText(row['team_name']+'  ·  '+row['zone'], Qt.ElideRight, rect.width()-20))
        painter.restore()


class ActionHistory(QWidget):
    def __init__(self, seek, parent=None):
        super().__init__(parent)
        self.seek = seek
        self.edit = None
        self.rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(3)
        bar = QHBoxLayout()
        self.team = QComboBox(); self.action = QComboBox(); self.player = QComboBox()
        for combo in (self.team,self.action,self.player):
            combo.setMinimumWidth(110); combo.setMaximumWidth(220)
            combo.currentIndexChanged.connect(self.filter_rows)
            bar.addWidget(combo)
        self.count = QLabel(); bar.addWidget(self.count); bar.addStretch()
        for text, callback in [('‹ Précédente',lambda:self.navigate(-1)),('Suivante ›',lambda:self.navigate(1)),('Dernière action',self.latest)]:
            button=QPushButton(text); button.clicked.connect(callback); bar.addWidget(button)
        layout.addLayout(bar)
        self.cards=QListWidget()
        self.cards.setFlow(QListView.LeftToRight)
        self.cards.setWrapping(False)
        self.cards.setResizeMode(QListView.Adjust)
        self.cards.setHorizontalScrollMode(QListView.ScrollPerPixel)
        self.cards.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards.setItemDelegate(ActionCardDelegate(self.cards))
        self.cards.setStyleSheet('QListWidget { background:#101b2c; border:0; }')
        self.cards.itemClicked.connect(self.open_item)
        self.cards.itemActivated.connect(self.open_item)
        layout.addWidget(self.cards)
        self.set_rows([])

    def set_rows(self, rows):
        if rows == self.rows and self.team.count(): return
        self.rows = rows
        options = [(self.team,'Toutes les équipes',sorted({(r['team'],r['team_name']) for r in rows if r['team']})),
                   (self.action,'Toutes les actions',sorted({(r['action'],r['label']) for r in rows},key=lambda p:p[1])),
                   (self.player,'Tous les joueurs',[(str(n),'N° '+str(n)) for n in sorted({r['number'] for r in rows if r['number']})])]
        for combo, title, values in options:
            selected=combo.currentData();combo.blockSignals(True);combo.clear();combo.addItem(title,'')
            for value,label in values:combo.addItem(label,value)
            at=combo.findData(selected);combo.setCurrentIndex(max(0,at));combo.blockSignals(False)
        self.filter_rows()

    def filter_rows(self, *_):
        if not hasattr(self,'cards'):return
        selected=self.cards.currentItem()
        key=selected.data(Qt.UserRole)['key'] if selected else None
        scroll=self.cards.horizontalScrollBar().value()
        at_end=scroll>=self.cards.horizontalScrollBar().maximum()-5
        self.cards.clear()
        for row in self.rows:
            if self.team.currentData() and row['team']!=self.team.currentData():continue
            if self.action.currentData() and row['action']!=self.action.currentData():continue
            if self.player.currentData() and str(row['number'])!=self.player.currentData():continue
            item=QListWidgetItem();item.setData(Qt.UserRole,row)
            item.setToolTip(row['time']+' · '+row['label']+' · '+row['detail']+'\nCliquer pour revoir et modifier cette action')
            self.cards.addItem(item)
            if row['key']==key:self.cards.setCurrentItem(item)
        self.count.setText(f'{self.cards.count()} actions')
        if at_end and self.cards.count():self.cards.scrollToItem(self.cards.item(self.cards.count()-1))
        else:self.cards.horizontalScrollBar().setValue(scroll)

    def open_item(self,item):
        row = item.data(Qt.UserRole)
        if self.edit:
            self.edit(row)
        else:
            self.seek(row['seconds'])

    def navigate(self,delta):
        if not self.cards.count():return
        row=self.cards.currentRow()
        row=(0 if delta>0 else self.cards.count()-1) if row<0 else max(0,min(self.cards.count()-1,row+delta))
        item=self.cards.item(row);self.cards.setCurrentItem(item);self.cards.scrollToItem(item);self.open_item(item)

    def latest(self):
        if not self.cards.count():return
        item=self.cards.item(self.cards.count()-1)
        self.cards.setCurrentItem(item);self.cards.scrollToItem(item);self.open_item(item)
