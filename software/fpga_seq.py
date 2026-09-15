"""Offline sequence editor and visualizer for the Sequence Controller."""

import json
import sys

import pandas as pd
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
import qdarkstyle

from sequence_config import DAC_CODEW, NDAC, NDIGITAL
from sequence_format import (
    ANALOG_DISPLAY_DECIMALS,
    DAC_LSB_VOLTS,
    MAX_ANALOG_VOLTS,
    MIN_ANALOG_VOLTS,
    SequenceFormatError,
    classify_analog_cell,
    code_to_voltage,
    dataframe_is_all_strings,
    format_voltage,
    load_sequence_json,
    normalize_analog_cell,
    normalize_digital_cell,
    normalize_sequence_dataframe,
    normalize_time_cell,
    save_sequence_json,
    voltage_to_code,
)

# Display settings.
WINDOW_TITLE = "Sequence Controller Visualizer"
WINDOW_SIZE = (800, 600)
STATIC_DIALOG_SIZE = (650, 400)
DEFAULT_HOLD_TIME = "100 ms"
STATUS_MESSAGE_DURATION_MS = 5000
DIGITAL_CONTROLS_PER_COLUMN = 12
ANALOG_CONTROLS_PER_COLUMN = 4
MAX_DAC_CODE = (1 << DAC_CODEW) - 1
POSITIVE_CELL_COLOR = QColor("#2e8b57")
NEGATIVE_CELL_COLOR = QColor("#b22222")
RAMP_DOT_COLOR = QColor("#ff3b30")
RAMP_MARKER_DIAMETER = 8
RAMP_MARKER_MARGIN = 4


class AnalogChannelSpinBox(QDoubleSpinBox):
    """DAC-code-aware editor: one step is exactly one 16-bit DAC code."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDecimals(ANALOG_DISPLAY_DECIMALS)
        self.setRange(MIN_ANALOG_VOLTS, MAX_ANALOG_VOLTS)
        self.setSingleStep(DAC_LSB_VOLTS)
        self.setKeyboardTracking(False)

    def stepBy(self, steps):
        """Move by integer DAC codes, including at the voltage limits."""
        code = max(
            0, min(MAX_DAC_CODE,
                   voltage_to_code(self.value()) + int(steps)))
        self.setValue(code_to_voltage(code))


class DigitalChannelLineEdit(QLineEdit):
    """Edit a digital value with arrow keys constrained to zero or one."""

    def keyPressEvent(self, event: QKeyEvent):
        """Handle digital increment/decrement keys and delegate other input."""
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            try:
                current_value = int(self.text()) if self.text() else 0
                if event.key() == Qt.Key.Key_Up:
                    new_value = min(1, current_value + 1)
                else:  # Key_Down
                    new_value = max(0, current_value - 1)

                self.setText(str(new_value))

            except ValueError:
                self.setText("0")
        else:
            super().keyPressEvent(event)


class SequenceTableDelegate(QStyledItemDelegate):
    """Render polarity and ramp markers and select channel-aware editors."""

    def background(self, index):
        """Return the polarity color for a populated channel cell."""
        if index.column() != 0 and index.row() != 0:
            channel_type = index.model().data(index.siblingAtColumn(0))
            value = index.model().raw_value(index)
            if channel_type and channel_type.startswith('D'):
                if value == '1':
                    return POSITIVE_CELL_COLOR
            elif channel_type and channel_type.startswith('A'):
                kind, num = classify_analog_cell(value)
                if kind in {'value', 'ramp'}:
                    if num > 0:
                        return POSITIVE_CELL_COLOR
                    elif num < 0:
                        return NEGATIVE_CELL_COLOR
        return None

    def paint(self, painter, option, index):
        """Draw the cell and an inset marker for ramp/continuation cells."""
        painter.save()
        bg_color = self.background(index)
        if bg_color:
            painter.fillRect(option.rect, bg_color)

        marker = False
        if index.column() > 0 and index.row() > 0:
            channel = index.model().data(index.siblingAtColumn(0))
            if channel and channel.startswith('A'):
                kind, _ = classify_analog_cell(index.model().raw_value(index))
                marker = kind in {'ramp', 'bypass'}

        paint_option = QStyleOptionViewItem(option)
        if marker:
            text_inset = RAMP_MARKER_DIAMETER + RAMP_MARKER_MARGIN + 1
            paint_option.rect = option.rect.adjusted(text_inset, 0, 0, 0)
        super().paint(painter, paint_option, index)

        if marker:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(RAMP_DOT_COLOR)
            painter.drawEllipse(
                option.rect.left() + RAMP_MARKER_MARGIN,
                option.rect.center().y() - RAMP_MARKER_DIAMETER // 2,
                RAMP_MARKER_DIAMETER,
                RAMP_MARKER_DIAMETER,
            )
        painter.restore()

    def createEditor(self, parent, option, index):
        """Choose a voltage or digital editor for a channel cell."""
        if index.column() > 0 and index.row() > 0:
            channel_type = index.model().data(index.siblingAtColumn(0))
            if channel_type and channel_type.startswith('A'):
                return AnalogChannelSpinBox(parent)
            elif channel_type and channel_type.startswith('D'):
                return DigitalChannelLineEdit(parent)

        return super().createEditor(parent, option, index)

    def setEditorData(self, editor, index):
        """Initialize an editor while retaining the cell ramp state."""
        if isinstance(editor, AnalogChannelSpinBox):
            kind, value = classify_analog_cell(index.model().raw_value(index))
            editor.setProperty('preserveRamp', kind == 'ramp')
            if kind == 'bypass':
                value = float(index.model().previous_analog_value(index))
            editor.setValue(value)
        elif isinstance(editor, DigitalChannelLineEdit):
            value = index.model().data(index, Qt.ItemDataRole.EditRole)
            editor.setText(str(int(value)))
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        """Commit the editor value using the canonical cell syntax."""
        if isinstance(editor, AnalogChannelSpinBox):
            text = format_voltage(editor.value())
            if editor.property('preserveRamp'):
                text += '>'
            model.setData(index, text, Qt.ItemDataRole.EditRole)
        elif isinstance(editor, DigitalChannelLineEdit):
            text = editor.text()
            try:
                value = int(text)
                # Ensure value is 0 or 1
                clamped_value = max(0, min(1, value))
                model.setData(index, clamped_value, Qt.ItemDataRole.EditRole)
            except ValueError:
                model.setData(index, 0, Qt.ItemDataRole.EditRole)
        else:
            super().setModelData(editor, model, index)


class SequenceTableModel(QAbstractTableModel):
    """Expose a canonical sequence DataFrame as a transposed Qt table.

    The DataFrame keeps its on-disk orientation; a Qt index maps to
    ``frame.iat[index.column(), index.row()]``. Voltage edits retain ramp
    markers, and removing a ramp also resolves its continuation cells.
    """
    NUM_ALLOWED_DIGITAL = NDIGITAL
    NUM_ALLOWED_ANALOG = NDAC
    ALLOWED_CHANNELS = [f'D{i}' for i in range(1, NUM_ALLOWED_DIGITAL + 1)
                       ] + [f'A{i}' for i in range(1, NUM_ALLOWED_ANALOG + 1)]

    def __init__(self, dataframe: pd.DataFrame, parent=None):
        super().__init__(parent)
        self._dataframe = normalize_sequence_dataframe(dataframe)

    def rowCount(self, parent=QModelIndex()) -> int:
        """Return the number of channel rows in this flat Qt model."""
        if parent.isValid():
            return 0
        return len(self._dataframe.columns)

    def columnCount(self, parent=QModelIndex()) -> int:
        """Return the label column plus the sequence time points."""
        if parent.isValid():
            return 0
        return len(self._dataframe)

    def raw_value(self, index: QModelIndex) -> str:
        """Return the stored string, including any analog ramp marker."""
        return self._dataframe.iat[index.column(), index.row()]

    def previous_analog_value(self, index: QModelIndex) -> str:
        """Find the preceding explicit analog value, defaulting to zero."""
        for point in range(index.column() - 1, 0, -1):
            kind, value = classify_analog_cell(self._dataframe.iat[point,
                                                                   index.row()])
            if kind in {'value', 'ramp'}:
                return format_voltage(value)
        return '0'

    def _has_open_ramp_before(self, index: QModelIndex) -> bool:
        """Whether the preceding cells start a ramp that has not ended."""
        in_ramp = False
        for point in range(1, index.column()):
            kind, _ = classify_analog_cell(self._dataframe.iat[point,
                                                               index.row()])
            if kind == 'ramp':
                in_ramp = True
            elif kind == 'value':
                in_ramp = False
        return in_ramp

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        """Return cell text or a ramp tooltip for the requested Qt role."""
        if index.isValid() and role in {
                Qt.ItemDataRole.DisplayRole,
                Qt.ItemDataRole.EditRole,
                Qt.ItemDataRole.ToolTipRole,
        }:
            val = self.raw_value(index)
            if index.column() == 0:
                return val
            else:
                channel_type = self._dataframe.iat[0, index.row()]
                if channel_type.startswith('D'):
                    return val
                elif channel_type.startswith('A'):
                    kind, num = classify_analog_cell(val)
                    if role == Qt.ItemDataRole.EditRole:
                        return val
                    if role == Qt.ItemDataRole.ToolTipRole:
                        if kind == 'ramp':
                            voltage = format_voltage(num, display=True)
                            return f"Ramp from {voltage} V"
                        if kind == 'bypass':
                            return "Bypass: continue the preceding Ramp"
                    if kind == 'bypass':
                        return 'Bypass'
                    if kind in {'value', 'ramp'}:
                        return format_voltage(num, display=True)
                    return val
                else:
                    return val
        return None

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole):
        """Validate and store a channel label or sequence cell edit."""
        if index.isValid() and role == Qt.ItemDataRole.EditRole:
            if index.column() == 0:
                value = str(value).strip()
                current = self._dataframe.iat[0, index.row()]
                used = set(self._dataframe.iloc[0].tolist()) - {current}
                if index.row() != 0 and (value == 'UND' or
                                         (value in self.ALLOWED_CHANNELS and
                                          value not in used)):
                    self._dataframe.iat[0, index.row()] = value
                    self.dataChanged.emit(index, index,
                                          [Qt.ItemDataRole.EditRole])
                    self._reset_channel_points(index.row(), value)
                    return True
                else:
                    QMessageBox.warning(
                        None, "Invalid Channel",
                        "This channel is either not allowed or is a duplicate.")
                    return False
            else:
                channel = self._dataframe.iat[0, index.row()]
                try:
                    if index.row() == 0:
                        stored = normalize_time_cell(value)
                    elif channel.startswith('D'):
                        stored = normalize_digital_cell(value)
                    elif channel.startswith('A'):
                        stored = normalize_analog_cell(value)
                        old_kind, _ = classify_analog_cell(
                            self.raw_value(index))
                        new_kind, _ = classify_analog_cell(stored)
                        if old_kind == 'ramp' and new_kind == 'value':
                            stored += '>'
                    else:
                        stored = str(value)
                    self._dataframe.iat[index.column(), index.row()] = stored
                    self.dataChanged.emit(index, index,
                                          [Qt.ItemDataRole.EditRole])
                    return True
                except SequenceFormatError as exc:
                    QMessageBox.warning(None, "Invalid Input", str(exc))
                    return False
        return False

    def set_ramp(self, index: QModelIndex, enabled: bool) -> bool:
        """Enable or remove the ramp-start marker at an analog point.

        Removing a ramp replaces its following bypass cells with its start
        voltage, preserving valid standalone values until the next endpoint.

        Args:
            index: Qt index of the analog time point.
            enabled: Whether the point should begin a ramp.

        Returns:
            True when the edit is valid and the model has been updated.
        """
        if not index.isValid() or index.column() == 0 or index.row() == 0:
            return False
        channel = self._dataframe.iat[0, index.row()]
        if not channel.startswith('A'):
            return False
        kind, value = classify_analog_cell(self.raw_value(index))
        if enabled:
            if index.column() == len(self._dataframe) - 1:
                return False
            base = self.previous_analog_value(
                index) if kind == 'bypass' else format_voltage(value)
            self._dataframe.iat[index.column(), index.row()] = base + '>'
        elif kind == 'ramp':
            base = format_voltage(value)
            self._dataframe.iat[index.column(), index.row()] = base
            point = index.column() + 1
            while point < len(self._dataframe) and self._dataframe.iat[
                    point, index.row()] == '>':
                self._dataframe.iat[point, index.row()] = base
                point += 1
        else:
            return False
        self.dataChanged.emit(
            index,
            self.index(index.row(),
                       self.columnCount() - 1),
            [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole],
        )
        return True

    def set_bypass(self, index: QModelIndex, enabled: bool) -> bool:
        """Mark a point as continuing an earlier analog ramp.

        A continuation needs an earlier open ramp and a later endpoint. When
        removed, consecutive continuation cells inherit the preceding voltage.

        Args:
            index: Qt index of the analog time point.
            enabled: Whether the point should continue a ramp.

        Returns:
            True when the edit is valid and the model has been updated.
        """
        if not index.isValid() or index.column() == 0 or index.row() == 0:
            return False
        channel = self._dataframe.iat[0, index.row()]
        if not channel.startswith('A'):
            return False
        kind, _ = classify_analog_cell(self.raw_value(index))
        if enabled:
            if index.column() == len(
                    self._dataframe) - 1 or not self._has_open_ramp_before(
                        index):
                return False
            self._dataframe.iat[index.column(), index.row()] = '>'
        elif kind == 'bypass':
            replacement = self.previous_analog_value(index)
            point = index.column()
            while point < len(self._dataframe) and self._dataframe.iat[
                    point, index.row()] == '>':
                self._dataframe.iat[point, index.row()] = replacement
                point += 1
        else:
            return False
        self.dataChanged.emit(
            index,
            self.index(index.row(),
                       self.columnCount() - 1),
            [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole],
        )
        return True

    def headerData(self,
                   section: int,
                   orientation: Qt.Orientation,
                   role=Qt.ItemDataRole.DisplayRole):
        """Return point numbers or user-assigned channel display names."""
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                if section == 0:
                    return "Channel"
                else:
                    return str(self._dataframe.index[section])
            else:
                return self._dataframe.columns[section]
        return None

    def _reset_channel_points(self, column, channel_type):
        """Reset data cells after a digital or analog channel reassignment."""
        if channel_type.startswith('D'):
            self._dataframe.iloc[1:, column] = '0'
        elif channel_type.startswith('A'):
            self._dataframe.iloc[1:, column] = '0'

    def setHeaderData(self,
                      section: int,
                      orientation: Qt.Orientation,
                      value,
                      role=Qt.ItemDataRole.EditRole):
        """Rename a display channel while preventing duplicate names."""
        if (role == Qt.ItemDataRole.EditRole and
                orientation == Qt.Orientation.Vertical):
            if value in self._dataframe.columns:
                return False  # Prevent duplicate column names
            self._dataframe.columns = self._dataframe.columns.tolist()
            self._dataframe.columns.values[section] = str(value)
            self.headerDataChanged.emit(orientation, section, section)
            return True
        return False

    def flags(self, index: QModelIndex):
        """Keep the Time label fixed; allow editing other valid cells."""
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        if index.column() == 0 and index.row() == 0:
            # Make the Time cell not editable
            return Qt.ItemFlag.ItemIsEnabled
        else:
            return (Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled |
                    Qt.ItemFlag.ItemIsEditable)


class StaticOutputsDialog(QDialog):
    """Edit the complete static TTL/DAC state using an existing connection.

    Values are sent in the server's existing order: all digital channels,
    followed by all analog channels, with each cell serialized as a string.
    """

    def __init__(self, server, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Static Outputs")
        self.resize(*STATIC_DIALOG_SIZE)

        self.checkbox_list = []
        self.spinbox_list = []
        self.server = server

        layout = QGridLayout()
        digital_columns = (NDIGITAL + DIGITAL_CONTROLS_PER_COLUMN -
                           1) // DIGITAL_CONTROLS_PER_COLUMN
        analog_columns = (NDAC + ANALOG_CONTROLS_PER_COLUMN -
                          1) // ANALOG_CONTROLS_PER_COLUMN

        for i in range(1, NDIGITAL + 1):
            checkbox = QCheckBox(f"D{i}")
            row = (i - 1) % DIGITAL_CONTROLS_PER_COLUMN
            col = (i - 1) // DIGITAL_CONTROLS_PER_COLUMN
            layout.addWidget(checkbox, row, col)
            self.checkbox_list.append(checkbox)

        for i in range(1, NDAC + 1):
            spinbox = AnalogChannelSpinBox()
            spinbox.setPrefix(f"A{i} ")
            row = (i - 1) % ANALOG_CONTROLS_PER_COLUMN
            col = digital_columns + (i - 1) // ANALOG_CONTROLS_PER_COLUMN
            layout.addWidget(spinbox, row, col)
            self.spinbox_list.append(spinbox)

        send_values_button = QPushButton("Send Static Values")
        send_values_button.clicked.connect(self.send_static_values)
        send_values_button.setEnabled(server is not None)
        layout.addWidget(
            send_values_button,
            max(DIGITAL_CONTROLS_PER_COLUMN, ANALOG_CONTROLS_PER_COLUMN),
            0,
            1,
            max(1, digital_columns + analog_columns),
        )

        self.setLayout(layout)

    def send_static_values(self):
        """Send all displayed static values through the supplied connection."""
        if self.server is None:
            return
        static_values = []
        # Static values use strings too; the server performs the conversion.
        for checkbox in self.checkbox_list:
            static_values.append('1' if checkbox.isChecked() else '0')

        for spinbox in self.spinbox_list:
            static_values.append(format_voltage(spinbox.value()))

        data = json.dumps(static_values)
        try:
            self.server.root.write_static_channels(data)
        except Exception as exc:
            # Handle transport and remote service errors at the UI boundary.
            QMessageBox.critical(self, "Static Output Error", str(exc))


class MainWindow(QMainWindow):
    """Manage independent segment tabs, sequence files, and static outputs.

    Args:
        server: Optional connected RPyC client. The default ``None`` keeps
            the visualizer offline and disables hardware output controls.
    """

    def __init__(self, server=None):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(*WINDOW_SIZE)

        self.tab_widget = QTabWidget()
        self.tab_widget.setTabPosition(
            QTabWidget.TabPosition.North)  # Ensure tabs are at the top

        self.table_views = []
        self.models = []
        self.file_paths = []  # Track file paths for each tab

        tab_names = ["Segment A"]

        for tab_name in tab_names:
            tab = QWidget()
            self._create_tab_content(tab)
            self.tab_widget.addTab(tab, tab_name)
            self.file_paths.append(None)  # Initialize with no file path

        self.tab_widget.addTab(QWidget(), "+")
        self.tab_widget.tabBarClicked.connect(self.on_tab_clicked)

        self.tab_widget.tabBar().setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.tab_widget.tabBar().customContextMenuRequested.connect(
            self.open_tab_context_menu)

        # Group box for the Sequence Preview
        self.sequence_group_box = QGroupBox("Sequence Viewer")
        self.sequence_group_box.setFlat(True)  # Hide the frame
        self.sequence_group_box.setStyleSheet(
            "QGroupBox { border: none; }")  # Remove border
        sequence_layout = QVBoxLayout()
        sequence_layout.addWidget(self.tab_widget)
        self.sequence_group_box.setLayout(sequence_layout)

        load_file_button = QPushButton("Load File")
        load_file_button.clicked.connect(self.load_file)
        save_file_button = QPushButton("Save File")
        save_file_button.clicked.connect(self.save_file)
        save_as_file_button = QPushButton("Save As")
        save_as_file_button.clicked.connect(self.save_as_file)
        file_operation_group = QGroupBox("File Operations")
        file_operation_layout = QVBoxLayout()
        file_operation_layout.addWidget(load_file_button)
        file_operation_layout.addWidget(save_file_button)
        file_operation_layout.addWidget(save_as_file_button)
        file_operation_group.setLayout(file_operation_layout)

        edit_outputs_button = QPushButton("Edit Static Outputs")
        edit_outputs_button.clicked.connect(self.open_static_outputs_dialog)
        edit_outputs_button.setEnabled(server is not None)
        if server is None:
            edit_outputs_button.setToolTip(
                "Provide a server connection to enable static outputs.")

        sequence_operation_group = QGroupBox("Sequence Operations")
        sequence_operation_layout = QVBoxLayout()
        sequence_operation_layout.addWidget(edit_outputs_button)
        sequence_operation_group.setLayout(sequence_operation_layout)

        operation_group = QGroupBox()

        operation_layout = QVBoxLayout()
        operation_layout.addWidget(file_operation_group)
        operation_layout.addWidget(sequence_operation_group)
        operation_group.setLayout(operation_layout)

        main_layout = QHBoxLayout()
        main_layout.addWidget(self.sequence_group_box)
        main_layout.addWidget(operation_group)

        central_widget = QWidget()
        central_widget.setLayout(main_layout)
        self.setCentralWidget(central_widget)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")

        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(
            lambda: self.status_bar.showMessage("Ready"))

        self.save_shortcut = QShortcut(QKeySequence.StandardKey.Save, self)
        self.save_shortcut.activated.connect(self.save_file)

        # The caller owns the connection; the editor starts offline by default.
        self.server = server

    def show_status_message(self, message, duration=STATUS_MESSAGE_DURATION_MS):
        """Show a temporary message in the status bar."""
        self.status_bar.showMessage(message)
        self.status_timer.start(duration)

    def open_static_outputs_dialog(self):
        """Open the static-output controls for the current connection."""
        dialog = StaticOutputsDialog(self.server, self)
        dialog.exec()

    def on_tab_clicked(self, index):
        """Create a segment when the final add-tab button is selected."""
        if index == self.tab_widget.count() - 1:  # Last tab is the "+" tab
            self.add_new_tab()

    def add_new_tab(self):
        """Ask for a segment name and insert a new editable sequence."""
        tab_name, ok = QInputDialog.getText(
            self,
            "New Tab",
            "Enter tab name:",
            text=f"Segment {chr(65 + len(self.table_views))}")
        if ok and tab_name:

            tab = QWidget()
            self._create_tab_content(tab)

            # Insert the new tab before the "+" tab
            self.tab_widget.insertTab(self.tab_widget.count() - 1, tab,
                                      tab_name)

            self.file_paths.append(None)

            # Switch to the new tab
            self.tab_widget.setCurrentIndex(self.tab_widget.count() - 2)

    def open_tab_context_menu(self, position):
        """Show deletion controls for an existing segment tab."""
        tab_index = self.tab_widget.tabBar().tabAt(position)

        # Don't show context menu for the "+" tab
        if tab_index == self.tab_widget.count() - 1:
            return

        if tab_index >= 0:
            menu = QMenu(self.tab_widget.tabBar())
            delete_tab_action = QAction("Delete Tab", self)
            delete_tab_action.triggered.connect(
                lambda: self.delete_tab(tab_index))
            menu.addAction(delete_tab_action)
            menu.exec(self.tab_widget.tabBar().mapToGlobal(position))

    def delete_tab(self, tab_index):
        """Remove a segment while retaining at least one editable tab."""
        if self.tab_widget.count() <= 2:  # 1 real tab + 1 "+" tab
            QMessageBox.warning(self, "Cannot Delete",
                                "Cannot delete the only remaining tab.")
            return

        self.tab_widget.removeTab(tab_index)
        if tab_index < len(self.table_views):
            self.table_views.pop(tab_index)
        if tab_index < len(self.models):
            self.models.pop(tab_index)
        if tab_index < len(self.file_paths):
            self.file_paths.pop(tab_index)

    def _create_tab_content(self, tab):
        """Create a sequence model, delegate, and view for one segment."""
        table_view = QTableView()
        self.table_views.append(table_view)

        data = {
            "Time": pd.Series(["Time", DEFAULT_HOLD_TIME]),
            "ChannelA": pd.Series(["D1", 0]),
            "ChannelB": pd.Series(["A1", 0]),
        }
        df = pd.DataFrame(data)
        model = SequenceTableModel(df)
        self.models.append(model)
        table_view.setModel(model)

        delegate = SequenceTableDelegate()
        table_view.setItemDelegate(delegate)

        table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table_view.customContextMenuRequested.connect(self.open_context_menu)

        # Layout for each tab
        tab_layout = QVBoxLayout()
        tab_layout.addWidget(table_view)
        tab.setLayout(tab_layout)

    def open_context_menu(self, position):
        """Show channel, point, and analog-ramp editing actions."""
        current_index = self.tab_widget.currentIndex()
        table_view = self.table_views[current_index]
        model = self.models[current_index]
        index = table_view.indexAt(position)
        if not index.isValid():
            return

        menu = QMenu(table_view)

        channel = model._dataframe.iat[0, index.row()]
        if index.column() > 0 and index.row() > 0 and channel.startswith('A'):
            kind, _ = classify_analog_cell(model.raw_value(index))

            ramp_action = QAction("Ramp", self)
            ramp_action.setCheckable(True)
            ramp_action.setChecked(kind == 'ramp')
            ramp_action.triggered.connect(
                lambda checked: self.toggle_ramp(current_index, index, checked))
            menu.addAction(ramp_action)

            bypass_action = QAction("Bypass", self)
            bypass_action.setCheckable(True)
            bypass_action.setChecked(kind == 'bypass')
            bypass_action.triggered.connect(lambda checked: self.toggle_bypass(
                current_index, index, checked))
            menu.addAction(bypass_action)
            menu.addSeparator()

        edit_name_action = QAction("Edit Channel Name", self)
        edit_name_action.triggered.connect(
            lambda: self.edit_channel_name(index.row(), current_index))
        menu.addAction(edit_name_action)

        add_row_action = QAction("Add Channel", self)
        add_row_action.triggered.connect(
            lambda: self.add_channel(current_index))
        menu.addAction(add_row_action)

        delete_row_action = QAction("Delete Channel", self)
        delete_row_action.triggered.connect(
            lambda: self.delete_channel(current_index))
        menu.addAction(delete_row_action)

        add_column_action = QAction("Add Point", self)
        add_column_action.triggered.connect(
            lambda: self.add_point(current_index))
        menu.addAction(add_column_action)

        delete_column_action = QAction("Delete Point", self)
        delete_column_action.triggered.connect(
            lambda: self.delete_point(current_index))
        menu.addAction(delete_column_action)

        move_up_action = QAction("Move Row Up", self)
        move_up_action.triggered.connect(
            lambda: self.move_row_up(current_index))
        menu.addAction(move_up_action)

        move_down_action = QAction("Move Row Down", self)
        move_down_action.triggered.connect(
            lambda: self.move_row_down(current_index))
        menu.addAction(move_down_action)

        menu.exec(table_view.mapToGlobal(position))

    def toggle_ramp(self, tab_index, index, enabled):
        """Apply a ramp edit and explain invalid endpoint placement."""
        model = self.models[tab_index]
        if not model.set_ramp(index, enabled):
            QMessageBox.warning(
                self,
                "Ramp",
                "Ramp must be placed on an analog cell "
                "before a later endpoint.",
            )

    def toggle_bypass(self, tab_index, index, enabled):
        """Apply a continuation edit and explain invalid ramp placement."""
        model = self.models[tab_index]
        if not model.set_bypass(index, enabled):
            QMessageBox.warning(
                self,
                "Bypass",
                "Bypass is valid only inside a Ramp "
                "and cannot be the final point.",
            )

    def edit_channel_name(self, section, tab_index):
        """Rename the descriptive label shown beside a channel."""
        model = self.models[tab_index]
        current_name = model._dataframe.columns[section]
        new_name, ok = QInputDialog.getText(self,
                                            "Edit Channel Name",
                                            "Edit channel name:",
                                            text=current_name)
        if ok and new_name and new_name != current_name:
            if new_name in model._dataframe.columns:
                QMessageBox.warning(self, "Duplicate Name",
                                    "This channel name already exists.")
            else:
                model.setHeaderData(section, Qt.Orientation.Vertical, new_name)

    def add_channel(self, tab_index):
        """Insert an unassigned channel after the selected channel."""
        model = self.models[tab_index]
        indexes = self.table_views[tab_index].selectionModel().selectedIndexes()
        if indexes:
            selected_row = indexes[0].row()
            channel_name = self.generate_unique_channel_name(
                "New Channel", model._dataframe)
            model._dataframe.insert(selected_row + 1, channel_name, "")
            model._dataframe.iloc[0, selected_row + 1] = "UND"
            model._dataframe.iloc[1:, selected_row + 1] = "0"
            model.layoutChanged.emit()
        else:
            QMessageBox.warning(self, "No Selection", "Please select a cell.")

    def delete_channel(self, tab_index):
        """Remove the selected channel while keeping Time and one output."""
        model = self.models[tab_index]
        indexes = self.table_views[tab_index].selectionModel().selectedIndexes()
        if indexes:
            selected_column = indexes[0].row()
            # Retain the Time column and at least one output channel.
            if selected_column == 0:
                QMessageBox.warning(self, "Cannot Delete",
                                    "Cannot delete the Time column.")
            elif len(model._dataframe.columns) > 2:
                column_name = model._dataframe.columns[selected_column]
                model._dataframe.drop(columns=column_name, inplace=True)
                model.layoutChanged.emit()
            else:
                QMessageBox.warning(
                    self, "Cannot Delete",
                    "Cannot delete the only remaining channel.")
        else:
            QMessageBox.warning(self, "No Selection", "Please select a cell.")

    def add_point(self, tab_index):
        """Insert a copy of the selected point after that point."""
        model = self.models[tab_index]
        indexes = self.table_views[tab_index].selectionModel().selectedIndexes()
        if indexes:
            selected_column = indexes[0].column()
            if selected_column == 0:

                new_row = model._dataframe.iloc[selected_column + 1].copy()
            else:

                new_row = model._dataframe.iloc[selected_column].copy()

            model._dataframe = pd.concat([
                model._dataframe.iloc[:selected_column + 1],
                pd.DataFrame([new_row]),
                model._dataframe.iloc[selected_column + 1:]
            ],
                                         ignore_index=True)
            model._dataframe.index = [
                str(i) for i in range(len(model._dataframe))
            ]
            model.layoutChanged.emit()
        else:
            QMessageBox.warning(self, "No Selection", "Please select a cell.")

    def delete_point(self, tab_index):
        """Remove the selected point while retaining one sequence point."""
        model = self.models[tab_index]
        indexes = self.table_views[tab_index].selectionModel().selectedIndexes()
        if indexes:
            selected_row = indexes[0].column()
            if len(model._dataframe) > 2 and selected_row > 0:
                model._dataframe.drop(
                    index=model._dataframe.index[selected_row], inplace=True)
                model._dataframe.reset_index(drop=True, inplace=True)
                model._dataframe.index = [
                    str(i) for i in range(len(model._dataframe))
                ]
                model.layoutChanged.emit()
            else:
                QMessageBox.warning(self, "Cannot Delete",
                                    "Cannot delete this point.")
        else:
            QMessageBox.warning(self, "No Selection", "Please select a cell.")

    def move_row_up(self, tab_index):
        """Move the selected channel upward without moving the Time row."""
        model = self.models[tab_index]
        table_view = self.table_views[tab_index]
        index = table_view.selectionModel().currentIndex()
        if index.isValid() and index.row() > 1:
            row = index.row()
            cols = list(model._dataframe.columns)
            cols[row - 1], cols[row] = cols[row], cols[row - 1]
            model._dataframe = model._dataframe[cols]
            model.layoutChanged.emit()
        else:
            QMessageBox.warning(self, "Cannot Move",
                                "Cannot move this channel.")

    def move_row_down(self, tab_index):
        """Move the selected channel downward within the table."""
        model = self.models[tab_index]
        table_view = self.table_views[tab_index]
        index = table_view.selectionModel().currentIndex()
        if index.isValid() and index.row() > 0 and index.row(
        ) < model.rowCount() - 1:
            row = index.row()
            cols = list(model._dataframe.columns)
            cols[row + 1], cols[row] = cols[row], cols[row + 1]
            model._dataframe = model._dataframe[cols]
            model.layoutChanged.emit()
        else:
            QMessageBox.warning(self, "Cannot Move",
                                "Cannot move this channel.")

    def load_file(self):
        """Load a validated JSON sequence into the current segment tab."""
        current_index = self.tab_widget.currentIndex()

        if current_index == self.tab_widget.count() - 1:
            return

        model = self.models[current_index]
        filename, _ = QFileDialog.getOpenFileName(self, "Load JSON", "",
                                                  "JSON Files (*.json)")
        if filename:
            try:
                new_df = load_sequence_json(filename)
                if self.verify_file(new_df):
                    model._dataframe = new_df
                    model.layoutChanged.emit()

                    self.file_paths[current_index] = filename
                    self.show_status_message(f"File loaded: {filename}")
            except Exception as e:
                QMessageBox.critical(self, "Load Error",
                                     f"Failed to load file:\n{str(e)}")

    def save_file(self):
        """Validate and save the current sequence to its existing path."""
        current_index = self.tab_widget.currentIndex()

        if current_index == self.tab_widget.count() - 1:
            return

        model = self.models[current_index]

        if self.file_paths[current_index] is None:
            # No file path, use Save As instead
            self.save_as_file()
            return

        try:
            model._dataframe = normalize_sequence_dataframe(model._dataframe)
            save_sequence_json(self.file_paths[current_index], model._dataframe)
            self.show_status_message(
                f"File saved: {self.file_paths[current_index]}")
        except Exception as e:
            # Show error dialog and offer Save As
            reply = QMessageBox.critical(
                self, "Save Error",
                f"Failed to save to {self.file_paths[current_index]}:\n"
                f"{str(e)}\n\n"
                "Would you like to save to a different location?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                self.save_as_file()

    def save_as_file(self):
        """Validate and save the current sequence to a selected JSON path."""
        current_index = self.tab_widget.currentIndex()

        if current_index == self.tab_widget.count() - 1:
            return

        model = self.models[current_index]
        filename, _ = QFileDialog.getSaveFileName(self, "Save JSON As", "",
                                                  "JSON Files (*.json)")
        if filename:
            try:
                model._dataframe = normalize_sequence_dataframe(
                    model._dataframe)
                save_sequence_json(filename, model._dataframe)

                self.file_paths[current_index] = filename
                self.show_status_message(f"File saved as: {filename}")
            except Exception as e:
                QMessageBox.critical(self, "Save Error",
                                     f"Failed to save file:\n{str(e)}")

    def verify_file(self, dataframe: pd.DataFrame) -> bool:
        """Check that a loaded table normalizes to canonical string cells."""
        try:
            normalized = normalize_sequence_dataframe(dataframe)
            return dataframe_is_all_strings(normalized)
        except SequenceFormatError as exc:
            QMessageBox.warning(self, "Invalid Sequence", str(exc))
            return False

    def generate_unique_channel_name(self, base_name, dataframe):
        """Return a display name that is absent from the table columns."""
        i = 1
        new_name = base_name
        while new_name in dataframe.columns:
            i += 1
            new_name = f"{base_name}_{i}"
        return new_name


def main() -> int:
    """Run the offline visualizer and return Qt's application exit code."""
    app = QApplication(sys.argv)
    app.setApplicationName(WINDOW_TITLE)
    app.setStyleSheet(qdarkstyle.load_stylesheet(qt_api="pyqt6"))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
