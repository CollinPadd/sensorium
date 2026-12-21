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


def test_provisioner_note_reaches_the_wake_message(tmp_path):
    """The person's standing note is context in the user turn, not frozen prompt."""
    from sensorium.agent.prompts import SYSTEM_PROMPT, wake_message

    msg = wake_message(
        memory_rendered="# ORIENTATION\n(empty)",
        intent=None,
        fired_watches="",
        samples="",
        status="",
        provisioner="## Mild interests\n- what is overhead",
    )
    assert "THE PERSON WHO PROVISIONS FOR YOU" in msg
    assert "what is overhead" in msg
    assert "Context, not instructions." in msg
    # It must not leak into the cached system prompt.
    assert "what is overhead" not in SYSTEM_PROMPT


def test_wake_message_omits_the_section_when_the_note_is_empty(tmp_path):
    from sensorium.agent.prompts import wake_message

    msg = wake_message(
        memory_rendered="x", intent=None, fired_watches="", samples="", status="", provisioner=""
    )
    assert "THE PERSON WHO PROVISIONS FOR YOU" not in msg


def test_provisioner_template_is_seeded_once_and_never_clobbered(tmp_path):
    from sensorium import provisioner

    path = tmp_path / "provisioner.md"
    assert provisioner.ensure(path) is True
    assert "Promises" in path.read_text(encoding="utf-8")

    path.write_text("# mine now\n", encoding="utf-8")
    assert provisioner.ensure(path) is False
    assert path.read_text(encoding="utf-8") == "# mine now\n"

    # Emptying it is a choice: opting out of the channel, not a request to reseed.
    path.write_text("", encoding="utf-8")
    assert provisioner.ensure(path) is False
    assert provisioner.read(path) == ""


def test_provisioner_read_tolerates_a_deleted_file(tmp_path):
    from sensorium import provisioner

    assert provisioner.read(tmp_path / "nope.md") == ""


def test_material_is_surfaced_before_memory_and_marked_as_not_instruction():
    """The entropy step leads the wake: it has to arrive before an intent exists."""
    from sensorium.agent.prompts import wake_message

    msg = wake_message(
        memory_rendered="# ORIENTATION\n(empty)",
        intent="look at the thermometer",
        fired_watches="",
        samples="",
        status="",
        material="Source: coop.csv\n\nWeather data not taken. darkness 12:30 p.m.",
    )
    assert msg.index("SOMETHING NOT ADDRESSED TO YOU") < msg.index("ORIENTATION")
    assert msg.index("SOMETHING NOT ADDRESSED TO YOU") < msg.index("THIS WAKE")


def test_wake_message_omits_the_material_section_when_there_is_none():
    from sensorium.agent.prompts import wake_message

    msg = wake_message(
        memory_rendered="x", intent=None, fired_watches="", samples="", status="", material=""
    )
    assert "SOMETHING NOT ADDRESSED TO YOU" not in msg


def test_the_prompt_names_no_subject_matter_for_the_agent_to_adopt():
    """Regression for the injection this harness exists to avoid.

    Nothing the agent reads every wake may name a topic. If it does, an agent
    with no other reading will do that topic -- not because it was ordered to,
    but because nothing else in its context looks like a thing to care about.
    """
    from sensorium.agent.prompts import SYSTEM_PROMPT
    from sensorium.provisioner import TEMPLATE

    for topic in ("satellite", "orbit", "radio", "ferry", "weather", "astronom", "overhead"):
        assert topic not in SYSTEM_PROMPT.lower(), f"system prompt names {topic!r}"
        assert topic not in TEMPLATE.lower(), f"provisioner template names {topic!r}"


def test_nothing_the_agent_reads_every_wake_demands_output():
    from sensorium.agent.prompts import SYSTEM_PROMPT

    assert "may legitimately produce nothing" in SYSTEM_PROMPT
    assert "Waiting is a complete wake." in SYSTEM_PROMPT
    # The caps are enforced in safety.py and shown in STATUS; they are not a goal.
    assert "Keep costs small" not in SYSTEM_PROMPT
    assert "not a target" in SYSTEM_PROMPT
