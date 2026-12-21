"""The wake loop, exercised with a stand-in for the model.

The fake client yields one assistant message and stops, which is enough to
check everything the *harness* is responsible for around the model: watches
evaluated before the agent wakes, sampling and recording, verbatim capture,
budget enforcement, auto-scheduling, spend accounting, and the refusal path.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from sensorium.agent.runtime import Runtime
from sensorium.config import Config


class _FakeRunner:
    def __init__(self, messages):
        self._messages = messages
        self.kwargs = None

    def __iter__(self):
        yield from self._messages


class _FakeClient:
    """Mimics client.beta.messages.tool_runner(**kw) -> iterable of messages."""

    def __init__(self, messages):
        self.calls = []
        outer = self

        class _Messages:
            def tool_runner(self, **kw):
                outer.calls.append(kw)
                return _FakeRunner(messages)

        self.beta = SimpleNamespace(messages=_Messages())


def _msg(text, stop="end_turn", inp=1200, out=300):
    return SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=inp,
            output_tokens=out,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop,
    )


@pytest.fixture
def cfg(tmp_path):
    c = Config(root=tmp_path / "var")
    c.enabled_transports = ("simulated",)
    return c


SDR_PREDICATE = {
    "type": "endpoint_present",
    "transport": "usb",
    "match": {"vid": "0bda", "pid": "2838"},
}


def test_wake_orchestration_end_to_end(cfg):
    client = _FakeClient([_msg("Looked around. Nothing yet. Scheduled a check.")])
    rt = Runtime(cfg, client=client, sim_elapsed=0)
    # Agent (in a previous life) asked for the dongle and set its own watch.
    req = rt.requests.file(title="RTL-SDR", question="q", rationale="r", kind="hardware", spec={})
    rt.requests.decide(req.id, approve=True)
    rt.watches.register(note="waiting on the SDR", predicate=SDR_PREDICATE, request_id=req.id)

    out = rt.wake()
    assert out.outcome == "completed"
    assert out.iterations == 1
    assert out.fired_watches == []  # dongle not present at sim_elapsed=0
    assert out.observations_recorded >= 0  # physiology is best-effort on any OS
    assert "Looked around" in rt.memory.read("verbatim")
    assert rt.wakes.pending(), "harness must guarantee a pending wake"
    assert out.usd > 0 and rt.spend.spent_today() == pytest.approx(out.usd)

    kw = client.calls[0]
    assert kw["model"] == cfg.model
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "first wake" in kw["messages"][0]["content"].lower()
    assert len(kw["tools"]) >= 12
    rt.close()


def test_fired_watch_reaches_the_agent_before_it_acts(cfg):
    client = _FakeClient([_msg("It arrived.")])
    rt = Runtime(cfg, client=client, sim_elapsed=10_000)  # dongle present
    req = rt.requests.file(
        title="RTL-SDR dongle", question="q", rationale="r", kind="hardware", spec={}
    )
    rt.requests.decide(req.id, approve=True)
    w = rt.watches.register(
        note="I have been checking the bus since I asked.",
        predicate=SDR_PREDICATE,
        request_id=req.id,
    )

    out = rt.wake()
    assert out.fired_watches == [f"{w.id} endpoint_present"]
    assert rt.requests.get(req.id).status == "fulfilled"

    sent = client.calls[0]["messages"][0]["content"]
    assert "WATCH" in sent and "FIRED" in sent
    assert "I have been checking the bus since I asked." in sent  # its own reason, handed back
    assert f"fulfils your request {req.id}" in sent
    assert "FIRED" in rt.memory.read("episodic")
    rt.close()


def test_a_watch_that_is_not_an_arrival_fires_through_the_same_path(cfg):
    """A sense going quiet is not an arrival, and needs no request at all."""
    from sensorium.observations import Observation

    client = _FakeClient([_msg("The BLE sensor has gone quiet.")])
    rt = Runtime(cfg, client=client)
    rt.observations.record(
        Observation(sensor="s", kind="env.temperature_c", value={"c": 21}, ts=time.time() - 200_000)
    )
    w = rt.watches.register(
        note="If env readings stop I want to know; it means the sensor or its battery died.",
        predicate={"type": "silence", "kind_prefix": "env.", "secs": 172_800},
    )
    out = rt.wake()
    assert out.fired_watches == [f"{w.id} silence"]
    assert "quiet_for_secs" in client.calls[0]["messages"][0]["content"]
    rt.close()


def test_watches_see_readings_taken_this_wake(cfg):
    """Sampling happens before evaluation, so a watch can fire on a fresh reading."""
    client = _FakeClient([_msg("ok")])
    rt = Runtime(cfg, client=client)
    w = rt.watches.register(
        note="tell me once I can perceive anything about myself",
        predicate={"type": "kind_exists", "kind_prefix": "self."},
    )
    out = rt.wake()
    # PhysiologySensor emits self.* on Linux/Android; on Windows it may emit
    # nothing, in which case the watch correctly does not fire.
    fired = out.fired_watches == [f"{w.id} kind_exists"]
    assert fired == (rt.observations.count(kind_prefix="self.") > 0)
    rt.close()


def test_daily_cap_refuses_before_first_request(cfg):
    cfg.daily_usd_cap = 0.0
    client = _FakeClient([_msg("should not run")])
    rt = Runtime(cfg, client=client)
    out = rt.wake()
    assert out.outcome.startswith("refused")
    assert client.calls == []
    rt.close()


def test_refusal_stop_reason_is_recorded(cfg):
    client = _FakeClient([_msg("", stop="refusal")])
    rt = Runtime(cfg, client=client)
    out = rt.wake()
    assert out.outcome == "refusal"
    rt.close()


def test_scheduled_wake_is_marked_fired_and_recurs(cfg):
    client = _FakeClient([_msg("nightly done")])
    rt = Runtime(cfg, client=client)
    w = rt.wakes.schedule("nightly check", at=time.time() - 5, recur_secs=86400)
    assert rt.wakes.due()
    rt.wake(w)
    assert not rt.wakes.due()
    pend = rt.wakes.pending()
    assert len(pend) == 1 and pend[0].intent == "nightly check"
    rt.close()


def test_status_text_is_offline(cfg):
    rt = Runtime(cfg)  # no client, no credentials
    text = rt.status_text()
    for section in ("## sensors", "## transports", "## memory", "## spend", "## policy"):
        assert section in text
    assert "simulated: available" in text
    rt.close()
