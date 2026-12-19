from __future__ import annotations

import asyncio
from uuid import uuid4

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QWidget

from agent.service import ChatService
from config import ModelProviderSettings
from llm.openai_compatible import fetch_available_models
from llm.model_sync import refresh_model_provider
from skills.catalog import SkillRecord
from skills.runtime import SkillExecutionError, SkillRuntime


class ChatWorker(QThread):
    completed = pyqtSignal(object)
    approval_required = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    step_added = pyqtSignal(object)
    after_skill_hook_failed = pyqtSignal(str)

    def __init__(
        self,
        message: str,
        *,
        skill_context: str = "",
        after_send_records: tuple[SkillRecord, ...] = (),
        skill_runtime: SkillRuntime | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.message = message
        self.skill_context = skill_context
        self.after_send_records = after_send_records
        self.skill_runtime = skill_runtime
        self.session_id = f"gui-{uuid4().hex}"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._decision: asyncio.Future[bool] | None = None

    def run(self) -> None:
        try:
            asyncio.run(self._run_conversation())
        except Exception as exc:
            self.failed.emit(str(exc))

    async def _run_conversation(self) -> None:
        self._loop = asyncio.get_running_loop()
        service = ChatService(on_step=self._emit_step)

        async def approve(pending) -> bool:
            self._decision = self._loop.create_future()
            self.progress.emit("approval")
            self.approval_required.emit(pending)
            return await self._decision

        try:
            self.progress.emit("agent_step")
            result = await service.achat_with_approval(
                self.message,
                self.session_id,
                self.skill_context,
                on_approval=approve,
            )
            if self.skill_runtime is not None:
                for record in self.after_send_records:
                    try:
                        self.skill_runtime.run_hook(record, "after_send", self.message, result.response)
                    except SkillExecutionError as exc:
                        self.after_skill_hook_failed.emit(str(exc))
            self.completed.emit(result)
        finally:
            await service.runner.close()

    def _emit_step(self, step: object) -> None:
        self.step_added.emit(step)

    def decide(self, approved: bool) -> None:
        if self._loop is not None and self._decision is not None and not self._decision.done():
            self._loop.call_soon_threadsafe(self._decision.set_result, approved)


class ModelRefreshWorker(QThread):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, provider_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.provider_name = provider_name

    def run(self) -> None:
        try:
            self.completed.emit(refresh_model_provider(self.provider_name))
        except Exception as exc:
            self.failed.emit(str(exc))


class ModelProbeWorker(QThread):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, provider: ModelProviderSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.provider = provider

    def run(self) -> None:
        try:
            self.completed.emit(list(fetch_available_models(self.provider)))
        except Exception as exc:
            self.failed.emit(str(exc))
