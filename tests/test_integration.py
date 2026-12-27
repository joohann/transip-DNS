"""Tests against a real Home Assistant; only the TransIP API and IP lookup are faked.

Run with: pytest tests  (needs pytest-homeassistant-custom-component)
"""
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.transip_dns.api import TransIPApiError, TransIPClient

DOMAIN = "transip_dns"
BASE = f"custom_components.{DOMAIN}"
RECORD = {"domain": "example.com", "name": "@", "record_type": "A"}
AAAA = {**RECORD, "record_type": "AAAA"}
OLD, NEW = "192.0.2.1", "192.0.2.2"
OLD6, NEW6 = "2001:db8::1", "2001:db8::2"


@pytest.fixture
def world():
    """The outside world: our address and the DNS zone."""
    state = {"v4": NEW, "v6": None, "dns": OLD}

    async def lookup(self, urls):
        return state["v6"] if "api6" in urls[0] else state["v4"]

    async def entries(self, token, domain):
        return [
            {"name": "@", "type": "A", "expire": 300, "content": state["dns"]},
            {"name": "@", "type": "AAAA", "expire": 300, "content": OLD6},
        ]

    async def patch_entry(self, token, domain, entry):
        state["dns"] = entry["content"]

    client = f"{BASE}.coordinator.TransIPClient"
    with (
        patch(f"{BASE}.coordinator.TransipDnsCoordinator._async_lookup_ip", lookup),
        patch(f"{client}.async_get_token", AsyncMock(return_value="t")),
        patch(f"{client}.async_list_dns_entries", entries),
        patch(f"{client}.async_patch_dns_entry", patch_entry),
    ):
        yield state


async def _setup(hass, **options):
    for component in ("http", "websocket_api"):
        assert await async_setup_component(hass, component, {})
    hass.config.components.add("frontend")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"login": "example", "private_key": "x"},
        options={"records": [RECORD], "panel_enabled": True, **options},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _ws(client, **message):
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def test_panel_saves(hass, world, hass_ws_client):
    entry = await _setup(hass)
    client = await hass_ws_client(hass)
    www = {**RECORD, "name": "www"}
    result = await _ws(client, type=f"{DOMAIN}/records/set", records=[RECORD, www])
    assert result["success"], result
    await hass.async_block_till_done()
    result = await _ws(client, type=f"{DOMAIN}/options/set", options={"update_interval": 30})
    assert result["success"], result
    await hass.async_block_till_done()
    assert entry.options["records"] == [RECORD, www]
    assert entry.options["update_interval"] == 30


async def test_failing_check_can_be_undone_from_panel(hass, world, hass_ws_client):
    entry = await _setup(hass, records=[AAAA])
    assert entry.state is ConfigEntryState.LOADED
    client = await hass_ws_client(hass)
    info = await _ws(client, type=f"{DOMAIN}/info")
    assert info["result"]["state"]["last_update_success"] is False
    assert (await _ws(client, type=f"{DOMAIN}/records/set", records=[RECORD]))["success"]
    await hass.async_block_till_done()
    info = await _ws(client, type=f"{DOMAIN}/info")
    assert info["result"]["state"]["last_update_success"] is True


async def test_no_deprecated_device_link(hass, world, caplog):
    entry = await _setup(hass)
    assert "deprecated" not in caplog.text
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
    hub = next(d for d in devices if (DOMAIN, entry.entry_id) in d.identifiers)
    child = next(d for d in devices if d.name == "example.com")
    assert child.via_device_id == hub.id


async def test_last_update_and_previous_survive_next_check(hass, world):
    entry = await _setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_refresh()
    record = coordinator.data["records"]["example.com|@|A"]
    assert record["status"] == "ok"
    assert record["last_updated"]
    assert record["previous_ip"] == OLD


async def test_history_removed_with_entry(hass, world, hass_storage):
    entry = await _setup(hass)
    key = f"{DOMAIN}.{entry.entry_id}"
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


@pytest.mark.parametrize("error", [aiohttp.ClientError("down"), TimeoutError()])
async def test_connection_errors_are_api_errors(hass, aioclient_mock, error):
    aioclient_mock.get("https://api.transip.nl/v6/domains", exc=error)
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    client = TransIPClient(hass, async_get_clientsession(hass), "x", "x")
    with pytest.raises(TransIPApiError):
        await client.async_list_domains("t")


async def test_missing_ipv6_does_not_block_ipv4(hass, world):
    entry = await _setup(hass, records=[RECORD, AAAA])
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.last_update_success
    assert world["dns"] == NEW
    records = coordinator.data["records"]
    assert records["example.com|@|A"]["status"] == "updated"
    assert records["example.com|@|AAAA"]["status"] == "error"
    assert records["example.com|@|AAAA"]["ip"] == OLD6
    assert "IPv6" in records["example.com|@|AAAA"]["error"]


async def test_ipv6_is_reported_without_aaaa_record(hass, world):
    world["v6"] = NEW6
    entry = await _setup(hass)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_ipv6")
    assert hass.states.get(entity_id).state == NEW6


@pytest.mark.parametrize(
    ("language", "title", "message"),
    [
        ("en", "updated", f"was updated to {NEW} (was {OLD})"),
        ("nl", "bijgewerkt", f"is bijgewerkt naar {NEW} (was {OLD})"),
        ("de", "updated", f"was updated to {NEW} (was {OLD})"),
    ],
)
async def test_notification_language(hass, world, language, title, message):
    hass.config.language = language
    with patch.object(persistent_notification, "async_create") as create:
        await _setup(hass)
    assert create.call_count == 1
    assert create.call_args.args[1] == f"example.com (A) {message}"
    assert create.call_args.kwargs["title"].endswith(f" {title}")


async def test_removed_record_takes_its_sensor_along(hass, world):
    other = {**RECORD, "domain": "example.org"}
    entry = await _setup(hass, records=[RECORD, AAAA, other])
    entities, devices = er.async_get(hass), dr.async_get(hass)

    def ids():
        found = er.async_entries_for_config_entry(entities, entry.entry_id)
        return {e.unique_id.removeprefix(f"{entry.entry_id}_") for e in found}

    def names():
        found = dr.async_entries_for_config_entry(devices, entry.entry_id)
        return {d.name for d in found if d.via_device_id}

    fixed = {"ipv4", "ipv6", "ipv4_previous", "ipv6_previous"}
    assert ids() == fixed | {"example.com|@|A", "example.com|@|AAAA", "example.org|@|A"}
    assert names() == {"example.com", "example.org"}

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "records": [RECORD]}
    )
    await hass.async_block_till_done()
    assert ids() == fixed | {"example.com|@|A"}
    assert names() == {"example.com"}
