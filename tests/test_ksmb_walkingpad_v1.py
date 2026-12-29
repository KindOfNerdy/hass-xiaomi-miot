import asyncio
import json
import time
from pathlib import Path

import pytest

from custom_components.xiaomi_miot.core.miio2miot import Miio2MiotHelper
from custom_components.xiaomi_miot.core.utils import DeviceException

MODEL = "ksmb.walkingpad.v1"

# response format from issue #261, made-up values of a running belt
RESPONSES = {
    "all": ["mode:1", "time:65", "sp:3.5", "dist:60", "cal:2500", "step:110"],
    "auto": [1],
    "state": ["run"],
}


async def test_ksmb_walkingpad_v1_poll(hass, load_miot_spec, monkeypatch):
    calls = []

    async def fake_sleep(delay, *args):
        calls.append(("sleep", delay))

    def blocking_sleep(delay):
        raise AssertionError("time.sleep blocks the event loop")

    class Device:
        async def async_send(self, method, params=None, **kwargs):
            calls.append((method, params[0]))
            return RESPONSES[params[0]]

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(time, "sleep", blocking_sleep)

    helper = Miio2MiotHelper.from_model(hass, MODEL, load_miot_spec(f"{MODEL}.json"))
    mapping = {f"prop.2.{piid}": {"siid": 2, "piid": piid} for piid in range(1, 9)}
    results = await helper.async_get_miot_props(Device(), mapping)

    assert calls == [
        ("get_prop", "all"),
        ("get_prop", "auto"),
        ("get_prop", "state"),
    ]
    assert {r["piid"]: r["value"] for r in results} == {
        1: True,
        2: 1,
        3: 1,
        4: 3.5,
        5: 60,
        6: 65,
        7: 110,
        8: 2500,
    }


class Pad:
    """Keeps its state and lets a test act in the middle of a poll."""

    def __init__(self):
        self.mode = 1
        self.speed = 4.6
        self.during_poll = None
        self.sent = []
        self.lost = set()
        self.polled = {}

    async def async_send(self, method, params=None, **kwargs):
        if method == "set_mode":
            self.mode = params[0]
        elif method == "set_speed":
            self.speed = float(params[0])
        if method != "get_prop":
            self.sent.append([method, params])
            return ["ok"]
        self.polled[params[0]] = kwargs
        if params[0] in self.lost:
            raise DeviceException("No response from the device 192.0.2.1")
        if params == ["all"]:
            result = [f"mode:{self.mode}", "time:65", f"sp:{self.speed}", "dist:60", "cal:2500", "step:110"]
            if self.during_poll:
                await self.during_poll()
            return result
        return RESPONSES[params[0]]


def make_helper(hass, load_miot_spec):
    spec = load_miot_spec(f"{MODEL}.json")
    extend = Path(__file__).parent.parent / "custom_components/xiaomi_miot/core/miot_specs_extend.json"
    spec.extend_specs(services=json.loads(extend.read_text(encoding="utf-8"))[MODEL])
    return Miio2MiotHelper.from_model(hass, MODEL, spec)


async def poll(helper, pad):
    mapping = {f"prop.2.{piid}": {"siid": 2, "piid": piid} for piid in [*range(1, 9), 101]}
    return {r["piid"]: r["value"] for r in await helper.async_get_miot_props(pad, mapping)}


async def test_ksmb_walkingpad_v1_operating_mode(hass, load_miot_spec):
    helper = make_helper(hass, load_miot_spec)
    pad = Pad()
    prop = helper.miot_spec.specs["prop.2.101"]
    assert prop.name == "operating_mode"
    assert prop.list_descriptions() == ["Automatic", "Manual", "Standby"]
    for value in (0, 1, 2):
        result = await helper.async_set_property(pad, 2, 101, value)
        assert result["code"] == 0
        assert pad.sent[-1] == ["set_mode", [value]]
        values = await poll(helper, pad)
        assert values[101] == value
        assert values[1] is (value != 2)


async def test_ksmb_walkingpad_v1_write_during_poll_wins(hass, load_miot_spec):
    helper = make_helper(hass, load_miot_spec)
    pad = Pad()

    async def write():
        await helper.async_set_property(pad, 2, 4, 4.4)
        await helper.async_set_property(pad, 2, 101, 0)

    pad.during_poll = write
    values = await poll(helper, pad)
    # the poll read 4.6 and manual before the write, both must not come through
    assert not {1, 4, 101} & set(values)
    assert values[7] == 110

    pad.during_poll = None
    values = await poll(helper, pad)
    assert (values[4], values[101]) == (4.4, 0)


async def test_ksmb_walkingpad_v1_lost_answer_keeps_the_rest(hass, load_miot_spec):
    helper = make_helper(hass, load_miot_spec)
    pad = Pad()
    pad.lost = {"auto", "state"}
    values = await poll(helper, pad)
    assert (values[4], values[7], values[101]) == (4.6, 110, 1)
    assert not {2, 3} & set(values)
    assert pad.polled["all"]["tries"] == 3

    pad.lost = {"all"}
    with pytest.raises(DeviceException):
        await poll(helper, pad)

    pad.lost = set()
    assert {2, 3} <= set(await poll(helper, pad))
