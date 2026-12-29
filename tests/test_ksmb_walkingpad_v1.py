import asyncio
import time

from custom_components.xiaomi_miot.core.miio2miot import Miio2MiotHelper

MODEL = "ksmb.walkingpad.v1"

# response format from issue #261, made-up values of a running belt
RESPONSES = {
    "all": ["mode:1", "time:65", "sp:3.5", "dist:60", "cal:2500", "step:110"],
    "auto": [1],
    "state": ["run"],
}


async def test_ksmb_walkingpad_v1_poll_waits_without_blocking(hass, load_miot_spec, monkeypatch):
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
        ("sleep", 2),
        ("get_prop", "auto"),
        ("sleep", 2),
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
