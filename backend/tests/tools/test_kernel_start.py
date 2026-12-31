"""The workspace kernel starts once, early when asked to, and never twice at the same time."""

import asyncio

import pytest

import adsci.kernel.manager as manager
from adsci.kernel.pool import KernelUserPool
from adsci.tools.base import ToolContext


class FakeKernel:
    started = 0
    closed = 0

    def __init__(self, sid, workdir, **kwargs):
        self.workdir = workdir
        self.gate = FakeKernel.gate

    async def start(self):
        FakeKernel.started += 1
        await self.gate.wait()

    def close_sync(self):
        FakeKernel.closed += 1


@pytest.fixture
def fake_kernel(monkeypatch):
    FakeKernel.started = FakeKernel.closed = 0
    FakeKernel.gate = asyncio.Event()
    monkeypatch.setattr(manager, "KernelSession", FakeKernel)
    return FakeKernel


def _ctx(session, settings, prestart=True):
    return ToolContext(session=session, settings=settings.model_copy(update={"prestart_kernel": prestart}))


async def test_a_prestarted_kernel_is_shared_by_the_first_step(session, settings, fake_kernel):
    ctx = _ctx(session, settings)
    ctx.prestart_kernel()
    ctx.prestart_kernel()  # a second question while it starts doesn't start another
    step = asyncio.ensure_future(ctx.kernel())  # the first Python step arrives before the kernel is up
    await asyncio.sleep(0)
    assert fake_kernel.started == 1 and not step.done()
    fake_kernel.gate.set()
    k = await step
    assert isinstance(k, FakeKernel) and session.kernel is k and session.kernel_starting is None
    assert await ctx.kernel() is k and fake_kernel.started == 1


async def test_prestart_is_off_when_disabled_or_kernels_come_from_a_pool(session, settings, fake_kernel):
    _ctx(session, settings, prestart=False).prestart_kernel()
    assert session.kernel_starting is None
    pool = session.kernel_pool
    session.kernel_pool = KernelUserPool(["sandbox1"], reaper=None)  # scarce: only a Python step takes one
    _ctx(session, settings).prestart_kernel()
    assert session.kernel_starting is None and fake_kernel.started == 0
    session.kernel_pool = pool


async def test_a_failed_prestart_is_retried_by_the_step(session, settings, fake_kernel, monkeypatch):
    calls = []

    async def flaky(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no kernel today")
        self.workdir = None

    monkeypatch.setattr(FakeKernel, "start", flaky)
    ctx = _ctx(session, settings)
    ctx.prestart_kernel()
    await asyncio.sleep(0.01)
    assert session.kernel_starting is None and session.kernel is None and FakeKernel.closed == 1
    assert isinstance(await ctx.kernel(), FakeKernel) and len(calls) == 2


async def test_stopping_the_session_cancels_a_start_in_flight(session, settings, fake_kernel):
    ctx = _ctx(session, settings)
    ctx.prestart_kernel()
    task = session.kernel_starting
    await asyncio.sleep(0)
    session.stop_kernel()
    await asyncio.sleep(0.01)
    assert task.cancelled() and session.kernel is None and fake_kernel.closed == 1
