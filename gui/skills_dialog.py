from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gui.theme import fluent_icon
from skills.catalog import SkillCatalog, SkillRecord
from skills.state import SkillState


class SkillChip(QFrame):
    def __init__(self, record: SkillRecord, *, persistent: bool, remove, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.setObjectName("SkillChip")
        name = QLabel(record.name + (" · 持续" if persistent else ""))
        name.setObjectName("SkillChipName")
        close = QToolButton()
        close.setObjectName("SkillChipRemove")
        close.setIcon(fluent_icon("CLOSE"))
        close.setToolTip("移除 Skill")
        close.setAccessibleName(f"移除 {record.name}")
        close.setFixedSize(24, 24)
        close.clicked.connect(remove)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 3, 3)
        layout.setSpacing(4)
        layout.addWidget(name)
        layout.addWidget(close)


class SkillListRow(QFrame):
    """Readable, stateful presentation for one Skill catalog entry."""

    def __init__(self, record: SkillRecord, *, script_status: str, status: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SkillListRow")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        icon = QLabel()
        icon.setObjectName("SkillRowIcon")
        icon.setPixmap(fluent_icon("APPLICATION").pixmap(20, 20))

        name = QLabel(record.name)
        name.setObjectName("SkillRowName")
        description = QLabel(record.description or "暂无简介")
        description.setObjectName("SkillRowDescription")
        description.setWordWrap(False)
        meta = QLabel(f"v{record.version or '-'} · {record.directory.name}")
        meta.setObjectName("SkillRowMeta")
        meta.setToolTip(str(record.directory))

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        text_column.addWidget(name)
        text_column.addWidget(description)
        text_column.addWidget(meta)

        badge = QLabel(f"{script_status} · {status}")
        badge.setObjectName("SkillRowStatus")
        badge.setProperty("state", "available" if record.available else "unavailable")
        badge.setWordWrap(True)
        badge.setMaximumWidth(156)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        layout.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(text_column, stretch=1)
        layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignTop)
        self.setMinimumHeight(76)


class SkillPickerDialog(QDialog):
    def __init__(self, catalog: SkillCatalog, parent: QWidget | None = None, *, state: SkillState | None = None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.state = state
        self.records: tuple[SkillRecord, ...] = ()
        self.selected_skill_id: str | None = None
        self.persistent = False
        self.request_kind = "attach"

        self.setObjectName("SkillPickerDialog")
        self.setWindowTitle("选择 Skill")
        self.resize(700, 520)
        self.setMinimumSize(620, 440)

        self.skill_list = QListWidget()
        self.skill_list.setObjectName("SkillList")
        self.skill_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mode_selector = QComboBox()
        self.mode_selector.setObjectName("SkillModeSelector")
        self.mode_selector.addItem("仅当前消息", False)
        self.mode_selector.addItem("持续于当前工作区", True)
        mode_label = QLabel("使用范围")
        mode_label.setObjectName("SkillModeLabel")
        self.refresh_button = QToolButton()
        self.refresh_button.setObjectName("SkillRefreshButton")
        self.refresh_button.setIcon(fluent_icon("SYNC"))
        self.refresh_button.setToolTip("刷新")
        self.refresh_button.setAccessibleName("刷新 Skill 列表")
        self.attach_button = QPushButton("添加")
        self.attach_button.setObjectName("DialogPrimaryButton")
        self.run_button = QPushButton("运行脚本")
        self.run_button.setObjectName("DialogSecondaryButton")
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("DialogSecondaryButton")

        title = QLabel("选择 Skill")
        title.setObjectName("SkillPickerTitle")
        subtitle = QLabel("将 Skill 添加到当前消息，或持续用于当前工作区")
        subtitle.setObjectName("SkillPickerSubtitle")

        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 4)
        header.setSpacing(3)
        header.addWidget(title)
        header.addWidget(subtitle)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        top_row.addWidget(mode_label)
        top_row.addWidget(self.mode_selector)
        top_row.addStretch()
        top_row.addWidget(self.refresh_button)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addWidget(self.run_button)
        actions.addStretch()
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.attach_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        layout.addLayout(header)
        layout.addLayout(top_row)
        layout.addWidget(self.skill_list, stretch=1)
        layout.addLayout(actions)

        self.refresh_button.clicked.connect(self.refresh)
        self.skill_list.itemSelectionChanged.connect(self._update_actions)
        self.attach_button.clicked.connect(self._attach)
        self.run_button.clicked.connect(self._run_on_demand)
        self.cancel_button.clicked.connect(self.reject)
        self.refresh()

    def refresh(self) -> None:
        current_id = self.selected_skill_id
        self.records = self.catalog.scan()
        self.skill_list.clear()
        for record in self.records:
            status = "可用" if record.available else f"不可用 · {record.issue}"
            script_status = "无脚本" if not record.has_scripts else "脚本已授权" if self.state is not None and self.state.is_authorized(record) else "脚本待授权"
            details = [record.description or "无简介", f"v{record.version or '-'} · {record.directory}", script_status, status]
            item = QListWidgetItem(f"{record.name}\n" + "\n".join(details))
            # Keep the rich text payload for tests and accessibility, but render the row widget only once.
            item.setForeground(QBrush(QColor(0, 0, 0, 0)))
            item.setData(Qt.ItemDataRole.UserRole, record.skill_id)
            item.setData(Qt.ItemDataRole.UserRole + 1, record)
            item.setSizeHint(QListWidgetItem().sizeHint())
            if not record.available:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self.skill_list.addItem(item)
            row = SkillListRow(record, script_status=script_status, status=status)
            item.setSizeHint(row.sizeHint())
            self.skill_list.setItemWidget(item, row)
            if record.available and record.skill_id == current_id:
                self.skill_list.setCurrentItem(item)
        if self.skill_list.currentItem() is None:
            for index in range(self.skill_list.count()):
                item = self.skill_list.item(index)
                record = item.data(Qt.ItemDataRole.UserRole + 1)
                if isinstance(record, SkillRecord) and record.available:
                    self.skill_list.setCurrentItem(item)
                    break
        self._update_actions()

    def selected_record(self) -> SkillRecord | None:
        item = self.skill_list.currentItem()
        record = item.data(Qt.ItemDataRole.UserRole + 1) if item is not None else None
        return record if isinstance(record, SkillRecord) else None

    def _update_actions(self) -> None:
        for index in range(self.skill_list.count()):
            item = self.skill_list.item(index)
            row = self.skill_list.itemWidget(item)
            if row is None:
                continue
            row.setProperty("selected", item is self.skill_list.currentItem())
            row.style().unpolish(row)
            row.style().polish(row)
        record = self.selected_record()
        available = record is not None and record.available
        self.attach_button.setEnabled(available)
        self.run_button.setEnabled(available and "on_demand" in record.hooks if record is not None else False)

    def _attach(self) -> None:
        record = self.selected_record()
        if record is None or not record.available:
            return
        self.selected_skill_id = record.skill_id
        self.persistent = bool(self.mode_selector.currentData())
        self.request_kind = "attach"
        self.accept()

    def _run_on_demand(self) -> None:
        record = self.selected_record()
        if record is None or not record.available or "on_demand" not in record.hooks:
            return
        self.selected_skill_id = record.skill_id
        self.persistent = bool(self.mode_selector.currentData())
        self.request_kind = "on_demand"
        self.accept()
