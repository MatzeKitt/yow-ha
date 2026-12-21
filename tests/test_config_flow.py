"""Tests for the YourOwnWeigh config flow."""

from __future__ import annotations

from http import HTTPStatus

from homeassistant.config_entries import SOURCE_USER, ConfigSubentry
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.yourownweigh.const import (
    CONF_USER_ID,
    CONF_USERS,
    DOMAIN,
    SUBENTRY_TYPE_USER,
)

from .conftest import PASSWORD, URL, readings_payload

PROBE = f"{URL}/api/users/0/readings"
USERS = f"{URL}/api/users"


def _mock_probe(aioclient_mock: AiohttpClientMocker, status=HTTPStatus.NOT_FOUND):
    aioclient_mock.get(
        PROBE,
        status=status,
        json={"error": "Unknown user"}
        if status == HTTPStatus.NOT_FOUND
        else {"error": "readings API password required"},
    )


def _mock_users(aioclient_mock: AiohttpClientMocker, *users: tuple[int, str, str]):
    aioclient_mock.get(
        USERS,
        json={
            "users": [
                {"id": user_id, "name": name, "short_name": short}
                for user_id, name, short in users
            ]
        },
    )


def _mock_users_unsupported(aioclient_mock: AiohttpClientMocker):
    """Mock a server before v0.6: the web UI redirects to its login page."""
    aioclient_mock.get(
        USERS, status=HTTPStatus.SEE_OTHER, headers={"Location": "/login"}
    )


async def _start_flow(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_URL: "yow.example.com/",
            CONF_PASSWORD: PASSWORD,
            CONF_VERIFY_SSL: True,
        },
    )


async def test_full_flow_select_users(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test picking users from the list of a v0.6+ server."""
    _mock_probe(aioclient_mock)
    _mock_users(aioclient_mock, (1, "Alex", "ALX"), (2, "Sam", "SAM"), (3, "Kim", ""))

    result = await _start_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_users"
    selector = result["data_schema"].schema[CONF_USERS].config
    assert selector["multiple"] is True
    assert selector["options"] == [
        {"value": "1", "label": "Alex (ALX)"},
        {"value": "2", "label": "Sam (SAM)"},
        {"value": "3", "label": "Kim"},
    ]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERS: ["1", "3"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "yow.example.com"
    assert result["data"] == {
        CONF_URL: URL,
        CONF_PASSWORD: PASSWORD,
        CONF_VERIFY_SSL: True,
    }
    users = sorted(
        (s.title, s.data[CONF_USER_ID], s.unique_id)
        for s in result["result"].subentries.values()
    )
    assert users == [("Alex", 1, "1"), ("Kim", 3, "3")]
    # Users are taken from the list: only the probe and the list are requested.
    assert aioclient_mock.call_count == 2


async def test_flow_select_no_users(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that a server without users creates the entry right away."""
    _mock_probe(aioclient_mock)
    _mock_users(aioclient_mock)
    result = await _start_flow(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].subentries == {}


async def test_full_flow_manual_users(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test entering users on a server that cannot list them (< v0.6)."""
    _mock_probe(aioclient_mock)
    _mock_users_unsupported(aioclient_mock)
    aioclient_mock.get(
        f"{URL}/api/users/ALX/readings",
        json=readings_payload([], user_id=1, name="Alex"),
    )
    aioclient_mock.get(
        f"{URL}/api/users/2/readings",
        json=readings_payload([], user_id=2, name="Sam"),
    )

    result = await _start_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual_users"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERS: "ALX, 2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "yow.example.com"
    assert result["data"] == {
        CONF_URL: URL,
        CONF_PASSWORD: PASSWORD,
        CONF_VERIFY_SSL: True,
    }
    entry = result["result"]
    assert entry.unique_id == URL
    users = sorted(
        (s.title, s.data[CONF_USER_ID], s.unique_id) for s in entry.subentries.values()
    )
    assert users == [("Alex", 1, "1"), ("Sam", 2, "2")]


async def test_flow_invalid_auth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a rejected password."""
    _mock_probe(aioclient_mock, HTTPStatus.UNAUTHORIZED)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: URL, CONF_PASSWORD: "wrong", CONF_VERIFY_SSL: True},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_flow_redirect(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test that an HTTP to HTTPS redirect is reported."""
    aioclient_mock.get(
        "http://yow.example.com/api/users/0/readings",
        status=HTTPStatus.PERMANENT_REDIRECT,
        headers={"Location": PROBE},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_URL: "http://yow.example.com",
            CONF_PASSWORD: PASSWORD,
            CONF_VERIFY_SSL: True,
        },
    )
    assert result["errors"] == {"base": "redirect"}


async def test_flow_not_yow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a server that answers with HTML."""
    aioclient_mock.get(PROBE, status=HTTPStatus.NOT_FOUND, text="<html>Not Found")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: URL, CONF_PASSWORD: PASSWORD, CONF_VERIFY_SSL: True},
    )
    assert result["errors"] == {"base": "invalid_response"}


async def test_flow_unknown_user(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test an unknown user reference."""
    _mock_probe(aioclient_mock)
    _mock_users_unsupported(aioclient_mock)
    aioclient_mock.get(
        f"{URL}/api/users/XYZ/readings",
        status=HTTPStatus.NOT_FOUND,
        json={"error": "Unknown user"},
    )
    result = await _start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERS: "XYZ"}
    )
    assert result["errors"] == {CONF_USERS: "unknown_user"}
    assert result["description_placeholders"] == {"user": "XYZ"}


async def test_flow_invalid_user_ref(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a malformed user list."""
    _mock_probe(aioclient_mock)
    _mock_users_unsupported(aioclient_mock)
    result = await _start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERS: "Alexander"}
    )
    assert result["errors"] == {CONF_USERS: "invalid_user_ref"}


async def test_flow_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that a server can only be added once."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: URL + "/", CONF_PASSWORD: PASSWORD, CONF_VERIFY_SSL: True},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test updating the password."""
    mock_config_entry.add_to_hass(hass)
    _mock_probe(aioclient_mock)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "new-password"


async def _start_subentry_flow(hass: HomeAssistant, entry: MockConfigEntry):
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_USER),
        context={"source": SOURCE_USER},
    )


async def test_add_user_subentry_select(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test picking a user from the server's list in a subentry flow."""
    mock_config_entry.add_to_hass(hass)
    _mock_users(aioclient_mock, (1, "Alex", "ALX"), (2, "Sam", "SAM"))

    result = await _start_subentry_flow(hass, mock_config_entry)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select"
    # Alex is already part of the fixture entry and is not offered again.
    assert result["data_schema"].schema[CONF_USER_ID].config["options"] == [
        {"value": "2", "label": "Sam (SAM)"}
    ]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_USER_ID: "2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    subentries: list[ConfigSubentry] = list(mock_config_entry.subentries.values())
    assert sorted((s.title, s.data[CONF_USER_ID]) for s in subentries) == [
        ("Alex", 1),
        ("Sam", 2),
    ]


async def test_add_user_subentry_all_added(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test aborting when every listed user is already added."""
    mock_config_entry.add_to_hass(hass)
    _mock_users(aioclient_mock, (1, "Alex", "ALX"))
    result = await _start_subentry_flow(hass, mock_config_entry)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_users_available"


async def test_add_user_subentry_invalid_auth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test aborting when the password is rejected while listing users."""
    mock_config_entry.add_to_hass(hass)
    aioclient_mock.get(
        USERS,
        status=HTTPStatus.UNAUTHORIZED,
        json={"error": "readings API password required"},
    )
    result = await _start_subentry_flow(hass, mock_config_entry)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_auth"


async def test_add_user_subentry_manual(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test adding a user by reference on a server before v0.6."""
    mock_config_entry.add_to_hass(hass)
    _mock_users_unsupported(aioclient_mock)
    aioclient_mock.get(
        f"{URL}/api/users/SAM/readings",
        json=readings_payload([], user_id=2, name="Sam"),
    )
    aioclient_mock.get(
        f"{URL}/api/users/ALX/readings",
        json=readings_payload([], user_id=1, name="Alex"),
    )

    result = await _start_subentry_flow(hass, mock_config_entry)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_USER_ID: "SAM"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    subentries: list[ConfigSubentry] = list(mock_config_entry.subentries.values())
    assert sorted(s.title for s in subentries) == ["Alex", "Sam"]

    # Alex is already part of the fixture entry.
    result = await _start_subentry_flow(hass, mock_config_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_USER_ID: "ALX"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
