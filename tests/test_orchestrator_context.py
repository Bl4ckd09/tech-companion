from __future__ import annotations

from unittest.mock import AsyncMock, Mock, patch

from app.android.device import DemoAndroidDevice
from app.holo.agent import ScreenObservation
from app.holo.demo import DemoHoloSession
from app.orchestrator import TechCompanion
from app.pioneer.client import ClassificationResult
from app.pioneer.intents import Intent
from app.tavily.client import SearchAnswer, SearchSource


def classification(intent: Intent, score: float = 0.9) -> ClassificationResult:
    return ClassificationResult(
        intent=intent,
        score=score,
        model_id="tuned-pioneer",
        latency_ms=12,
    )


class ContextualRouter:
    def __init__(self) -> None:
        self.requests: list[str] = []

    async def classify(self, text: str) -> ClassificationResult:
        self.requests.append(text)
        if "Screen title: Settings" in text:
            return classification(Intent.INCREASE_TEXT_SIZE)
        return classification(Intent.OTHER)


class ScamRouter:
    async def classify(self, text: str) -> ClassificationResult:
        del text
        return classification(Intent.POSSIBLE_SCAM)


class FakeObserver:
    last_latency_ms = 24

    def __init__(self) -> None:
        self.calls = 0

    async def observe(
        self,
        image_bytes: bytes,
        user_request: str,
    ) -> ScreenObservation:
        del image_bytes, user_request
        self.calls += 1
        return ScreenObservation(
            screen_title="Settings",
            current_app="Android Settings",
            summary="The main Settings list is visible with Display highlighted.",
            visible_controls=["Display", "Sound and vibration"],
            sensitive_screen=False,
        )

class FakePublicSearch:
    async def search(self, query: str) -> SearchAnswer:
        del query
        return SearchAnswer(
            answer="Android provides font-size controls in Settings.",
            sources=(
                SearchSource(
                    title="Change text size",
                    url="https://support.google.com/android/example",
                    content="Open Settings and choose Font size.",
                ),
            ),
            latency_ms=33,
        )


def companion(
    router: object,
    observer: FakeObserver,
    public_search: object | None = None,
) -> TechCompanion:
    return TechCompanion(
        device=DemoAndroidDevice(),
        intent_router=router,
        visual_factory=lambda goal: DemoHoloSession(goal),
        visual_provider_name="demo-holo",
        android_provider_name="demo-emulator",
        screen_observer=observer,
        public_search=public_search,
    )


async def test_screen_observation_refines_an_ambiguous_request() -> None:
    router = ContextualRouter()
    observer = FakeObserver()

    response = await companion(router, observer).start("Make this easier to see")

    assert len(router.requests) == 2
    assert observer.calls == 2
    assert response.intent == Intent.INCREASE_TEXT_SIZE.value
    assert response.status == "guidance"
    assert response.action is not None
    assert response.diagnostics["screen_title"] == "Settings"


class SensitiveOnSecondLook(FakeObserver):
    async def observe(self, image_bytes: bytes, user_request: str) -> ScreenObservation:
        observation = await super().observe(image_bytes, user_request)
        if self.calls >= 2:
            return observation.model_copy(update={"sensitive_screen": True})
        return observation


async def test_plan_blocks_a_sensitive_screen_after_the_first_look() -> None:
    observer = SensitiveOnSecondLook()
    response = await companion(ContextualRouter(), observer).start("Make this easier to see")
    assert observer.calls == 2
    assert response.status == "blocked"
    assert response.action is None


async def test_risk_gate_runs_before_screen_observation() -> None:
    observer = FakeObserver()

    response = await companion(ScamRouter(), observer).start(
        "Support wants remote access"
    )

    assert response.status == "blocked"
    assert observer.calls == 0
    assert response.screenshot_url is None

async def test_explicit_public_lookup_uses_search_without_a_screenshot() -> None:
    observer = FakeObserver()

    response = await companion(
        ContextualRouter(),
        observer,
        FakePublicSearch(),
    ).start("Find official Android font-size instructions")

    assert response.status == "complete"
    assert observer.calls == 0
    assert response.screenshot_url is None
    assert "support.google.com" in response.instruction
    assert response.diagnostics["search_latency_ms"] == 33


async def test_search_requires_an_official_source() -> None:
    from app.tavily.client import TavilySearchClient

    search = TavilySearchClient("synthetic")
    for results in ([], None, [{"title": "Guide", "url": "https://android.com/", "content": "  "}],
                    [{"title": "Guide", "url": "https://android.com.example.org/", "content": "Bad"}]):
        search.client.search = AsyncMock(return_value={"answer": "Unsupported claim", "results": results})
        observer = FakeObserver()
        response = await companion(ContextualRouter(), observer, search).start("Find official Android help")
        assert response.status == "error"
        assert response.action is None and response.screenshot_url is None
        assert "Unsupported claim" not in response.instruction
        assert observer.calls == 0


async def test_bad_capture_stops_before_observation() -> None:

    for capture in (b"", b"corrupt", OSError("offline")):
        observer = FakeObserver()
        app = companion(ContextualRouter(), observer)
        app.device.screenshot = Mock(side_effect=[capture])
        response = await app.start("Make this easier to see")
        assert response.status == "error"
        assert response.screenshot_url is None and response.action is None
        assert observer.calls == 0


async def test_done_requires_a_measured_increase() -> None:
    from app.schemas import ExecuteActionRequest

    for changed in (False, True):
        app = companion(ContextualRouter(), FakeObserver())
        if not changed:
            app.device.execute = Mock()
        response = await app.start("Make this easier to see")
        with patch("app.orchestrator.asyncio.sleep", new=AsyncMock()):
            for _ in range(3):
                assert response.status == "guidance"
                response = await app.execute(response.session_id, ExecuteActionRequest())
        assert response.status == ("complete" if changed else "error")
        if not changed:
            assert response.action is None


async def test_terminal_fallback_does_not_prove_success() -> None:
    from app.holo.fallback import DeterministicHoloFallback, INCREASE_TEXT_SIZE_PLAN

    for capture in (b"", b"corrupt", DemoAndroidDevice().screenshot()):
        app = companion(ContextualRouter(), FakeObserver())
        response = await app.start("Make this easier to see")
        session = app.sessions[response.session_id]
        app.device.screenshot = Mock(return_value=capture)
        app.fallback = DeterministicHoloFallback(Mock())
        session.visual = Mock(step_number=1, last_reasoning=None, next_step=AsyncMock(side_effect=ValueError()))
        session.fallback_index = len(INCREASE_TEXT_SIZE_PLAN) - 1
        response = await app.refresh(response.session_id)
        assert response.status == "error"
        assert response.action is None
        if response.screenshot_url is None:
            session.visual.next_step.assert_not_awaited()
            assert app.screen_observer.calls == 2


async def test_fallback_requires_readable_larger_scale() -> None:
    from app.holo.fallback import DeterministicHoloFallback, INCREASE_TEXT_SIZE_PLAN

    for scale, status in [(1.25, "complete"), (0.9, "error"), (OSError(), "error")]:
        app = companion(ContextualRouter(), FakeObserver())
        response = await app.start("Make this easier to see")
        session = app.sessions[response.session_id]
        app.device.font_scale = Mock(side_effect=[scale])
        app.fallback = DeterministicHoloFallback(Mock())
        session.visual = Mock(step_number=1, last_reasoning=None, next_step=AsyncMock(side_effect=ValueError()))
        session.fallback_index = len(INCREASE_TEXT_SIZE_PLAN) - 1
        response = await app.refresh(response.session_id)
        assert response.fallback_used and response.status == status
        if status == "error":
            assert response.action is None
