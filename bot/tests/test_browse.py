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


def test_main_menu_exposes_oldest_order_categories_genres_and_moods():
    markup = main_inline()
    callback_data = {
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    }
    assert "browse:oldest:1" in callback_data
    assert "categories:page:1" in callback_data
    assert "genres:page:1" in callback_data
    assert "moods:page:1" in callback_data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "handler", "api_method", "expected_callback"),
    [
        ("genre", browse.genres_handler, "genres", "genre:42:1"),
        ("mood", browse.moods_handler, "moods", "mood:42:1"),
    ],
)
async def test_taxonomy_handlers_show_wordpress_terms(monkeypatch, kind, handler, api_method, expected_callback):
    update, message = _message_update()
    request = AsyncMock(return_value={"results": [{"id": 42, "name": "نمونه", "count": 8}]})
    monkeypatch.setattr(browse.api, api_method, request)

    await handler(update, SimpleNamespace(args=[]))

    request.assert_awaited_once_with()
    markup = message.reply_text.await_args_list[-1].kwargs["reply_markup"]
    buttons = [button for row in markup.inline_keyboard for button in row]
    assert any(button.callback_data == expected_callback for button in buttons)
    assert any("نمونه" in button.text for button in buttons)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "api_method"),
    [("genre", "genre_songs"), ("mood", "mood_songs")],
)
async def test_taxonomy_songs_callback_uses_wordpress_and_escapes_term_name(monkeypatch, kind, api_method):
    query = SimpleNamespace(
        data=f"{kind}:45:2",
        answer=AsyncMock(),
        message=SimpleNamespace(chat=SimpleNamespace()),
        edit_message_text=AsyncMock(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_message=query.message,
        effective_chat=SimpleNamespace(send_action=AsyncMock()),
    )
    request = AsyncMock(return_value={
        "term": {"id": 45, "name": "Pop <script>"},
        "results": [{"id": 81, "song": "نمونه", "artist": "هنرمند", "type": "آهنگ"}],
        "total": 12,
        "page": 2,
        "per_page": 5,
    })
    monkeypatch.setattr(browse.api, api_method, request)

    await browse.taxonomy_songs_callback(update, SimpleNamespace())

    request.assert_awaited_once_with(45, page=2, per_page=5, sort="oldest")
    final_text = query.edit_message_text.await_args_list[-1].args[0]
    assert "Pop &lt;script&gt;" in final_text
    assert "نمونه" in final_text
    markup = query.edit_message_text.await_args_list[-1].kwargs["reply_markup"]
    buttons = [button for row in markup.inline_keyboard for button in row]
    assert any(button.callback_data == f"{kind}:45:1" for button in buttons)
    assert any(button.callback_data == f"{kind}:45:3" for button in buttons)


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

    request.reset_mock()
    await client.genres()
    request.assert_awaited_once_with("GET", "genres")

    request.reset_mock()
    await client.moods()
    request.assert_awaited_once_with("GET", "moods")

    request.reset_mock()
    await client.genre_songs(42, page=2, per_page=5, sort="oldest")
    request.assert_awaited_once_with(
        "GET",
        "genres/42/songs",
        {"page": 2, "per_page": 5, "sort": "oldest"},
    )

    request.reset_mock()
    await client.mood_songs(19, page=1, per_page=5, sort="newest")
    request.assert_awaited_once_with(
        "GET",
        "moods/19/songs",
        {"page": 1, "per_page": 5, "sort": "newest"},
    )


@pytest.mark.asyncio
async def test_api_client_rejects_invalid_category_id():
    client = AhangBanAPI(base="https://example.com/wp-json/ahangban/v1", token="test")
    with pytest.raises(ValueError, match="شناسهٔ دسته‌بندی"):
        await client.category_songs(0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "expected_message"),
    [("genre_songs", "شناسهٔ ژانر"), ("mood_songs", "شناسهٔ حال‌وهوا")],
)
async def test_api_client_rejects_invalid_music_taxonomy_term_ids(method, expected_message):
    client = AhangBanAPI(base="https://example.com/wp-json/ahangban/v1", token="test")
    with pytest.raises(ValueError, match=expected_message):
        await getattr(client, method)(0)
