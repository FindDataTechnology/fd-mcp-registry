"""PUT /api/skills/{path}: a bad SKILL.md URL is a 4xx, not a 500.

The service raises ``SkillUrlValidationError`` before persisting when a repoint
target is unreachable. The route must translate that into a client error (the
create path already does), otherwise the API answers 500 for an ordinary bad
input.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from registry.api import skill_routes
from registry.api.skill_routes import router as skill_router
from registry.auth.dependencies import nginx_proxied_auth
from registry.auth.csrf import verify_csrf_token_flexible
from registry.exceptions import SkillUrlValidationError
from registry.schemas.skill_models import SkillCard

pytestmark = pytest.mark.unit

SKILL_PATH = "pdf-tools"
ADMIN_CTX = {"username": "admin", "is_admin": True, "ui_permissions": {}}


def _skill() -> SkillCard:
    return SkillCard(
        path="/skills/pdf-tools",
        name="pdf-tools",
        description="Test skill",
        skill_md_url="https://example.com/SKILL.md",
        owner="admin",
    )


def _client(user_context: dict) -> TestClient:
    app = FastAPI()
    app.include_router(skill_router, prefix="/api")
    app.dependency_overrides[nginx_proxied_auth] = lambda: user_context
    app.dependency_overrides[verify_csrf_token_flexible] = lambda: None
    return TestClient(app)


def _body() -> dict:
    return {
        "name": "pdf-tools",
        "description": "Test skill",
        "skill_md_url": "https://example.com/SKILL.md",
    }


def test_bad_new_url_maps_to_400() -> None:
    service = MagicMock()
    service.get_skill = AsyncMock(return_value=_skill())
    service.update_skill = AsyncMock(
        side_effect=SkillUrlValidationError(
            "https://example.com/gone/SKILL.md", "unreachable"
        )
    )

    with (
        patch.object(skill_routes, "get_skill_service", return_value=service),
        patch.object(
            skill_routes,
            "_user_can_modify_skill",
            return_value=True,
        ),
        patch.object(
            skill_routes,
            "check_registration_gate",
            new=AsyncMock(return_value=SimpleNamespace(allowed=True)),
        ),
    ):
        response = _client(ADMIN_CTX).put(f"/api/skills/{SKILL_PATH}", json=_body())

    assert response.status_code == 400
    assert "invalid skill.md url" in response.json()["detail"].lower()
    service.update_skill.assert_awaited_once()
