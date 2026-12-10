from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.api_client import AhangBanAPI
from bot.handlers import browse
from bot.utils.keyboards import main_inline


def _message_update():
    message = SimpleNamespace(reply_text=AsyncMock())
    chat = SimpleNamespace(send_action=AsyncMock())
    update = SimpleNamespace(
        callback_query=None,
        effective_message=message,
        message=message,
        effective_chat=chat,
    )
    return update, message


@pytest.mark.asyncio
async def test_oldest_handler_requests_wp_publication_order(monkeypatch):
    update, message = _message_update()
    request = AsyncMock(return_value={
        "results": [{"id": 25, "song": "نمونه", "artist": "هنرمند", "type": "آهنگ"}],
        "total": 1,
        "per_page": 5,
    })
    monkeypatch.setattr(browse.api, "latest", request)

    await browse.oldest_handler(update, SimpleNamespace(args=[]))

    request.assert_awaited_once_with(page=1, per_page=5, sort="oldest")
    text = message.reply_text.await_args_list[-1].args[0]
    assert "آثار از قدیمی به جدید" in text
    assert "نمونه" in text


@pytest.mark.asyncio
async def test_categories_handler_uses_wordpress_categories(monkeypatch):
    update, message = _message_update()
    request = AsyncMock(return_value={"results": [{"id": 17, "name": "پاپ", "count": 4}]})
    monkeypatch.setattr(browse.api, "categories", request)

    await browse.categories_handler(update, SimpleNamespace(args=[]))

    request.assert_awaited_once_with()
    markup = message.reply_text.await_args_list[-1].kwargs["reply_markup"]
    buttons = [button for row in markup.inline_keyboard for button in row]
    assert any(button.callback_data == "category:17:1" for button in buttons)


@pytest.mark.asyncio
async def test_category_songs_are_requested_oldest_first(monkeypatch):
    query = SimpleNamespace(
        data="category:17:1",
        answer=AsyncMock(),
        message=SimpleNamespace(chat=SimpleNamespace()),
        edit_message_text=AsyncMock(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_message=query.message,
        effective_chat=SimpleNamespace(send_action=AsyncMock()),
    )
    context = SimpleNamespace()
    request = AsyncMock(return_value={
        "category": {"id": 17, "name": "پاپ"},
        "results": [{"id": 25, "song": "نمونه", "artist": "هنرمند", "type": "آهنگ"}],
        "total": 1,
        "page": 1,
        "per_page": 5,
    })
    monkeypatch.setattr(browse.api, "category_songs", request)

    await browse.category_songs_callback(update, context)

    request.assert_awaited_once_with(17, page=1, per_page=5, sort="oldest")
    final_text = query.edit_message_text.await_args_list[-1].args[0]
    assert "پاپ" in final_text
    assert "از قدیمی به جدید" in final_text
    assert "نمونه" in final_text


def test_main_menu_exposes_oldest_order_and_categories():
    markup = main_inline()
    callback_data = {
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    }
    assert "browse:oldest:1" in callback_data
    assert "categories:page:1" in callback_data


@pytest.mark.asyncio
async def test_api_client_sends_order_and_category_id_to_wordpress(monkeypatch):
    client = AhangBanAPI(base="https://example.com/wp-json/ahangban/v1", token="test")
    request = AsyncMock(return_value={})
    monkeypatch.setattr(client, "_request", request)

    await client.latest(page=2, per_page=5, sort="oldest")
    request.assert_awaited_once_with("GET", "latest", {"page": 2, "per_page": 5, "sort": "oldest"})

    request.reset_mock()
    await client.categories()
    request.assert_awaited_once_with("GET", "categories")

    request.reset_mock()
    await client.category_songs(17, page=3, per_page=5, sort="oldest")
    request.assert_awaited_once_with(
        "GET",
        "categories/17/songs",
        {"page": 3, "per_page": 5, "sort": "oldest"},
    )


@pytest.mark.asyncio
async def test_api_client_rejects_invalid_category_id():
    client = AhangBanAPI(base="https://example.com/wp-json/ahangban/v1", token="test")
    with pytest.raises(ValueError, match="شناسهٔ دسته‌بندی"):
        await client.category_songs(0)
