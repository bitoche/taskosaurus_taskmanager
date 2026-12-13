"""Проверки сохранения и изоляции личных тем."""

import pytest

from taskmanager.core.security import create_access_token
from taskmanager.schemas.themes import ThemePreferences
from taskmanager.services.theme_service import ThemeRevisionConflict, ThemeService

CUSTOM_ID = "2ee667c9-ee96-4f98-bca0-20bb91da06bb"


@pytest.mark.anyio
async def test_theme_service_keeps_revision_and_owner(session, test_user, second_user):
    service = ThemeService(session)
    original = ThemePreferences(active_theme="nord")
    saved = await service.save(test_user.user_id, original)
    await session.commit()
    await session.refresh(test_user)

    assert saved.revision == 1
    assert service.read(test_user) == saved
    assert service.read(second_user) == ThemePreferences()
    with pytest.raises(ThemeRevisionConflict):
        await service.save(test_user.user_id, original)


@pytest.mark.anyio
async def test_theme_api_validates_palette_and_keeps_profiles_separate(client, test_user, second_user):
    def auth(user):
        token = create_access_token({"sub": str(user.user_id), "role": user.role})
        return {"Authorization": f"Bearer {token}"}

    path = "/api/users/me/themes"
    assert (await client.get(path)).status_code == 401
    palette = {
        "id": CUSTOM_ID,
        "name": "Планер",
        "mode": "dark",
        "colors": dict(background="#102030", surface="#182b3f", text="#ffffff", accent="#85ebf0", spotlight="#6499ff"),
    }
    data = {"active_theme": CUSTOM_ID, "custom_themes": [palette], "revision": 0}
    owner = auth(test_user)
    assert (await client.put(path, headers=owner, json={**data, "user_id": second_user.user_id})).status_code == 422
    invalid = {**palette, "colors": {**palette["colors"], "surface": "url(example)"}}
    assert (await client.put(path, headers=owner, json={**data, "custom_themes": [invalid]})).status_code == 422
    assert (await client.put(path, headers=owner, json={**data, "custom_themes": []})).status_code == 422
    saved = await client.put(path, headers=owner, json=data)
    assert saved.status_code == 200
    assert (await client.get(path, headers=owner)).json() == {**data, "revision": 1}
    assert (await client.get(path, headers=auth(second_user))).json() == ThemePreferences().model_dump()
    assert (await client.put(path, headers=owner, json=data)).status_code == 409
