"""Smoke test of the composition root: every role wires without touching the network.

06 A9 says pipeline tests never call ``build_container``; this test only checks the wiring
itself (constructor signatures, roles, the maps seam), so a broken composition root fails here
rather than at worker start. The real maps collectors are the default (``test_maps_factory.py``);
here an injected ``MapsFactory`` of scripted fakes stands in for them.
"""

from leadatlas.bootstrap import MapsContext, MapsPorts, build_container
from leadatlas.domain import CollectMode
from leadatlas.jobs import TASK_RUN_CANARY, TASK_RUN_EXPORT, TASK_RUN_JOB
from leadatlas.maps import HybridCollector
from tests.fakes import FakeBrowsers, FakeDetailEnricher
from tests.integration.pipeline.fakes import ScriptCollector
from tests.unit.jobs.bootstrap_support import settings

CHORES = ["canary", "breaker_sweep", "export_cleanup"]
"""The maintenance chores of the worker, in the order the composition root appends them."""


def fake_maps(context: MapsContext) -> MapsPorts:
    collector = ScriptCollector(context.clock)
    return MapsPorts(
        collectors=dict.fromkeys(CollectMode, collector),
        detail=FakeDetailEnricher(),
        browsers=(FakeBrowsers(),),
    )


async def test_api_role_has_no_pipeline() -> None:
    container = build_container(settings(), "api")
    assert container.deps is None
    assert container.runner is None
    assert container.exporter is None
    assert container.canary is None
    assert container.geocoder is not None
    assert container.registry.names("job") == ()
    assert container.registry.names("aux") == ()
    assert container.chores == []
    await container.aclose()


async def test_worker_role_wires_pipeline_and_tasks() -> None:
    container = build_container(settings(), "worker", maps=fake_maps)
    assert container.deps is not None
    assert container.runner is not None
    assert container.exporter is not None
    assert container.canary is not None
    assert container.registry.names("job") == (TASK_RUN_JOB,)
    assert container.registry.names("aux") == (TASK_RUN_CANARY, TASK_RUN_EXPORT)
    assert [name for name, _ in container.chores] == CHORES
    assert len(container.deps.browsers) == 2  # the maps owner and the website renderer
    worker = container.make_worker()
    assert worker.worker_id.count(":") == 2
    await container.aclose()


async def test_worker_role_needs_no_injected_maps_factory() -> None:
    """``maps`` has a production default: a bare build wires the real collectors."""
    container = build_container(settings(), "cli")
    try:
        deps = container.deps
        assert deps is not None
        assert set(deps.collectors) == set(CollectMode)
        assert isinstance(deps.collectors[CollectMode.HYBRID], HybridCollector)
    finally:
        await container.aclose()
