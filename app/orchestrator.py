from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from io import BytesIO
from typing import Callable, Protocol

from PIL import Image

from app.android.device import AndroidDevice
from app.holo.agent import ScreenObservation
from app.holo.fallback import DeterministicHoloFallback
from app.pioneer.client import ClassificationResult
from app.pioneer.intents import INTENT_CONFIG, Intent, IntentConfig
from app.pioneer.router import IntentRouter
from app.tavily.client import SearchAnswer, is_explicit_public_lookup
from app.schemas import (
    Action,
    ClickAction,
    DoneAction,
    ExecuteActionRequest,
    ProviderStatus,
    SessionResponse,
    SwipeAction,
)


class VisualSession(Protocol):
    step_number: int
    last_latency_ms: int | None
    last_reasoning: str | None

    async def next_step(self, image_bytes: bytes): ...
    def record_result(self, action: Action, result: str) -> None: ...

class ScreenObserver(Protocol):
    last_latency_ms: int | None

    async def observe(
        self,
        image_bytes: bytes,
        user_request: str,
    ) -> ScreenObservation: ...

class PublicSearch(Protocol):
    async def search(self, query: str) -> SearchAnswer: ...


@dataclass(slots=True)
class CompanionSession:
    session_id: str
    user_text: str
    classification: ClassificationResult
    config: IntentConfig
    visual: VisualSession | None = None
    screenshot: bytes | None = None
    initial_font_scale: float | None = None
    current_action: Action | None = None
    status: str = "guidance"
    instruction: str = ""
    fallback_used: bool = False
    fallback_index: int = 0
    visual_latency_ms: int | None = None
    screen_observation: ScreenObservation | None = None
    observation_latency_ms: int | None = None
    search_latency_ms: int | None = None
    search_sources: tuple[str, ...] = ()
    started_at: float = field(default_factory=time.time)


class TechCompanion:
    def __init__(
        self,
        *,
        device: AndroidDevice,
        intent_router: IntentRouter,
        visual_factory: Callable[[str], VisualSession],
        visual_provider_name: str,
        android_provider_name: str,
        fallback: DeterministicHoloFallback | None = None,
        screen_observer: ScreenObserver | None = None,
        public_search: PublicSearch | None = None,
    ) -> None:
        self.device = device
        self.intent_router = intent_router
        self.visual_factory = visual_factory
        self.visual_provider_name = visual_provider_name
        self.android_provider_name = android_provider_name
        self.fallback = fallback
        self.screen_observer = screen_observer
        self.public_search = public_search
        self.sessions: dict[str, CompanionSession] = {}
        self.lock = asyncio.Lock()

    async def start(self, user_text: str) -> SessionResponse:
        classification = await self.intent_router.classify(user_text)
        config = INTENT_CONFIG[classification.intent]
        session = CompanionSession(
            session_id=uuid.uuid4().hex,
            user_text=user_text,
            classification=classification,
            config=config,
        )
        self.sessions[session.session_id] = session

        if self._apply_risk_gate(session):
            return self._response(session)
        if self.public_search is not None and is_explicit_public_lookup(user_text):
            search_answer = await self.public_search.search(user_text)
            session.search_latency_ms = search_answer.latency_ms
            if not search_answer.sources or not search_answer.answer.strip():
                session.status = "error"
                session.instruction = "I couldn't find an official source. Try a more specific search."
                return self._response(session)
            session.status = "complete"
            session.search_sources = tuple(
                source.url for source in search_answer.sources
            )
            source_lines = "\n".join(
                f"- {source.title}: {source.url}"
                for source in search_answer.sources
            )
            session.instruction = search_answer.answer
            if source_lines:
                session.instruction += f"\n\nSources:\n{source_lines}"
            return self._response(session)

        device_status = None
        if (
            classification.intent is Intent.OTHER
            and self.screen_observer is not None
        ):
            device_status = await asyncio.to_thread(self.device.status)
            if not device_status.connected:
                session.status = "error"
                session.instruction = device_status.detail
                return self._response(session)
            screenshot = await self._capture()
            if not screenshot:
                session.status = "error"
                session.instruction = "I couldn't read the screen. Check the connection and try again."
                return self._response(session)
            observation = await self.screen_observer.observe(
                screenshot,
                user_text,
            )
            session.screen_observation = observation
            session.observation_latency_ms = self.screen_observer.last_latency_ms
            if observation.sensitive_screen:
                session.status = "blocked"
                session.instruction = (
                    "This screen may contain personal information. Describe the problem "
                    "without sharing account, payment, or authentication details."
                )
                return self._response(session)
            visible_controls = ", ".join(observation.visible_controls)
            contextual_request = (
                f"{user_text}\n"
                f"Current app: {observation.current_app}\n"
                f"Screen title: {observation.screen_title}\n"
                f"Screen summary: {observation.summary}\n"
                f"Visible controls: {visible_controls}"
            )
            refined = await self.intent_router.classify(contextual_request)
            if refined.intent is not Intent.OTHER:
                session.classification = refined
                session.config = INTENT_CONFIG[refined.intent]
                config = session.config
                if self._apply_risk_gate(session):
                    return self._response(session)

        if config.goal is None:
            session.status = "unsupported"
            if session.screen_observation is None:
                session.instruction = (
                    "This prototype currently supports making Android text larger."
                )
            else:
                session.instruction = (
                    f"I can see {session.screen_observation.screen_title}, but I need "
                    "a more specific request before suggesting an action."
                )
            return self._response(session)

        if device_status is None:
            device_status = await asyncio.to_thread(self.device.status)
        if not device_status.connected:
            session.status = "error"
            session.instruction = device_status.detail
            return self._response(session)

        session.initial_font_scale = await self._font_scale()
        if session.initial_font_scale is None:
            session.status = "error"
            session.instruction = "I couldn't check the current text size. Please reconnect and try again."
            return self._response(session)
        await asyncio.to_thread(self.device.launch_settings)
        session.visual = self.visual_factory(config.goal)
        session.screenshot = await self._capture()
        await self._plan_next(session)
        return self._response(session)

    async def execute(
        self, session_id: str, request: ExecuteActionRequest
    ) -> SessionResponse:
        async with self.lock:
            session = self._session(session_id)
            if session.status != "guidance" or session.current_action is None:
                return self._response(session)
            action = session.current_action
            if isinstance(action, DoneAction):
                await self._verify_completion(session)
                return self._response(session)

            if request.mode == "manual":
                await asyncio.to_thread(
                    self.device.tap_normalized, request.x, request.y
                )
                result = "The user tapped the mirrored screen."
            else:
                await asyncio.to_thread(self.device.execute, action)
                result = f"The {action.type} action completed."
            if session.visual is not None:
                session.visual.record_result(action, result)
            if session.fallback_used:
                session.fallback_index += 1
            await asyncio.sleep(0.35)
            session.screenshot = await self._capture()
            await self._plan_next(session)
            return self._response(session)

    async def refresh(self, session_id: str) -> SessionResponse:
        async with self.lock:
            session = self._session(session_id)
            if session.status != "guidance":
                return self._response(session)
            session.screenshot = await self._capture()
            if session.screenshot and session.current_action is not None and session.visual is not None:
                session.visual.record_result(
                    session.current_action,
                    "The user requested a fresh view of the screen.",
                )
            await self._plan_next(session)
            return self._response(session)

    async def reset(self) -> None:
        async with self.lock:
            await asyncio.to_thread(self.device.reset)
            self.sessions.clear()

    def screenshot(self, session_id: str) -> bytes:
        session = self._session(session_id)
        if session.screenshot is None:
            raise KeyError("This session has no screenshot")
        return session.screenshot

    def _apply_risk_gate(self, session: CompanionSession) -> bool:
        if session.config.risk == "high":
            session.status = "blocked"
            session.instruction = (
                "Do not continue. A legitimate bank or support service should not "
                "request remote control of your phone."
            )
            return True
        if session.config.risk == "confirm":
            session.status = "blocked"
            session.instruction = (
                "This action can permanently remove data. Ask a trusted person to "
                "review it before continuing."
            )
            return True
        return False

    async def _capture(self) -> bytes | None:
        try:
            data = await asyncio.to_thread(self.device.screenshot)
            with Image.open(BytesIO(data)) as image:
                image.load()
            return data
        except Exception:
            return None

    async def _font_scale(self) -> float | None:
        try:
            return await asyncio.to_thread(self.device.font_scale)
        except Exception:
            return None

    async def _verify_completion(self, session: CompanionSession) -> None:
        scale = await self._font_scale()
        if (session.screenshot and session.initial_font_scale is not None
                and scale is not None and scale > session.initial_font_scale):
            session.status = "complete"
            session.instruction = "The Android text size is larger."
            session.current_action = DoneAction(summary=session.instruction)
        else:
            session.status = "error"
            session.current_action = None
            session.instruction = "I couldn't confirm that the text size increased. Check the Font size slider."

    async def _plan_next(self, session: CompanionSession) -> None:
        if not session.screenshot:
            session.status = "error"
            session.current_action = None
            session.instruction = "I couldn't read the screen. Check the connection and try again."
            return
        if session.visual is None:
            raise RuntimeError("The visual session is not ready")
        if self.screen_observer is not None:
            observation = await self.screen_observer.observe(session.screenshot, session.user_text)
            session.screen_observation = observation
            session.observation_latency_ms = self.screen_observer.last_latency_ms
            if observation.sensitive_screen:
                session.status = "blocked"
                session.current_action = None
                session.instruction = (
                    "This screen may contain personal information. Describe the problem "
                    "without sharing account, payment, or authentication details."
                )
                return
        for _ in range(2):
            try:
                step = await session.visual.next_step(session.screenshot)
                action = step.to_action()
                instruction = instruction_for(action)
                latency_ms = session.visual.last_latency_ms
                break
            except Exception:
                continue
        else:
            try:
                if self.fallback is None:
                    raise RuntimeError("No fallback available")
                action, instruction, latency_ms = await self.fallback.action_for(
                    session.screenshot, session.fallback_index
                )
                session.fallback_used = True
            except Exception:
                session.status = "error"
                session.current_action = None
                session.instruction = "The visual guide could not find the next step."
                return
        session.current_action = action
        session.instruction = instruction
        session.visual_latency_ms = latency_ms
        if isinstance(action, DoneAction):
            await self._verify_completion(session)
        else:
            session.status = "guidance"

    def _session(self, session_id: str) -> CompanionSession:
        try:
            return self.sessions[session_id]
        except KeyError as exc:
            raise KeyError(f"Unknown session {session_id}") from exc

    def _response(self, session: CompanionSession) -> SessionResponse:
        diagnostics = {
            "intent_model": session.classification.model_id,
            "intent_score": session.classification.score,
            "intent_latency_ms": session.classification.latency_ms,
            "visual_latency_ms": session.visual_latency_ms,
            "visual_steps": session.visual.step_number if session.visual else 0,
            "fallback_index": session.fallback_index,
        }
        if session.visual and session.visual.last_reasoning:
            diagnostics["visual_reasoning"] = session.visual.last_reasoning
        if session.screen_observation is not None:
            diagnostics["observation_latency_ms"] = session.observation_latency_ms
            diagnostics["screen_title"] = session.screen_observation.screen_title
            diagnostics["screen_app"] = session.screen_observation.current_app
        if session.search_latency_ms is not None:
            diagnostics["search_latency_ms"] = session.search_latency_ms
            diagnostics["search_sources"] = list(session.search_sources)
        return SessionResponse(
            session_id=session.session_id,
            status=session.status,
            user_text=session.user_text,
            intent=session.classification.intent.value,
            risk=session.config.risk,
            understood_as=session.config.understood_as,
            instruction=session.instruction,
            action=session.current_action,
            screenshot_url=(
                f"/api/screenshot?session_id={session.session_id}&v={time.time_ns()}"
                if session.screenshot is not None
                else None
            ),
            providers=ProviderStatus(
                intent_router=session.classification.source,
                visual_agent=self.visual_provider_name,
                android=self.android_provider_name,
            ),
            fallback_used=session.fallback_used,
            diagnostics=diagnostics,
        )


def instruction_for(action: Action) -> str:
    if isinstance(action, ClickAction):
        return f"Tap {action.element}."
    if isinstance(action, SwipeAction):
        return f"Move {action.element} to the right."
    return action.summary
