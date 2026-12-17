from __future__ import annotations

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
