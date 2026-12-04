"""A skill URL repoint must refresh the content baseline, not just the URL.

``update_skill`` used to persist a new ``skill_md_url`` while leaving
``content_version`` / ``content_integrity`` pointing at the old body. The next
``GET /content`` then saw a hash mismatch, called it drift, and auto-disabled the
skill. These tests pin the "repoint recomputes the baseline" contract, including
the failure rollback and the no-op path.
"""

from unittest.mock import AsyncMock, patch

import pytest

from registry.exceptions import SkillUrlValidationError
from registry.schemas.skill_models import (
    ContentIntegrity,
    SkillCard,
    SkillResourceManifest,
)
from registry.services.skill_service import SkillService

_OLD_URL = "https://raw.githubusercontent.com/acme/skills/main/old/SKILL.md"
_NEW_URL = "https://raw.githubusercontent.com/acme/skills/main/new/SKILL.md"


def _existing_skill() -> SkillCard:
    return SkillCard(
        path="/skills/demo-skill",
        id="demo-skill",
        name="demo-skill",
        description="A demo skill.",
        skill_md_url=_OLD_URL,
        skill_md_raw_url=_OLD_URL,
        content_version="old-version",
        content_integrity=ContentIntegrity(composite_hash="old-composite"),
    )


def _service(existing: SkillCard) -> tuple[SkillService, AsyncMock]:
    service = SkillService()
    repo = AsyncMock()
    repo.get.return_value = existing
    repo.update.return_value = existing
    service._repo = repo
    service._search_repo = AsyncMock()
    return service, repo


@pytest.mark.asyncio
async def test_repointing_url_recomputes_content_baseline() -> None:
    """A valid new URL persists new version + integrity for the new body."""
    service, repo = _service(_existing_skill())
    manifest = SkillResourceManifest()
    integrity = ContentIntegrity(composite_hash="new-composite")
    validation = {
        "content_version": "new-version",
        "content_updated_at": "2026-12-04T00:00:00+00:00",
    }

    with (
        patch(
            "registry.services.skill_service._validate_skill_md_url",
            new=AsyncMock(return_value=validation),
        ),
        patch(
            "registry.services.skill_service._discover_skill_resources",
            new=AsyncMock(return_value=manifest),
        ),
        patch(
            "registry.services.skill_service._compute_content_integrity",
            new=AsyncMock(return_value=integrity),
        ) as compute,
    ):
        await service.update_skill("/skills/demo-skill", {"skill_md_url": _NEW_URL})

    persisted = repo.update.await_args.args[1]
    assert persisted["skill_md_url"] == _NEW_URL
    assert str(persisted["skill_md_raw_url"]) == _NEW_URL
    assert persisted["content_version"] == "new-version"
    assert persisted["content_updated_at"] == "2026-12-04T00:00:00+00:00"
    assert persisted["content_integrity"]["composite_hash"] == "new-composite"
    # The companion manifest feeds the integrity pass and is stored with it.
    compute.assert_awaited_once()
    assert compute.await_args.args[1] is manifest
    assert persisted["resource_manifest"] == manifest.model_dump(mode="json")


@pytest.mark.asyncio
async def test_unreachable_new_url_rejects_update_and_keeps_old_value() -> None:
    """Validation failure aborts before persisting: no half-updated row."""
    service, repo = _service(_existing_skill())

    with patch(
        "registry.services.skill_service._validate_skill_md_url",
        new=AsyncMock(side_effect=SkillUrlValidationError(_NEW_URL, "unreachable")),
    ):
        with pytest.raises(SkillUrlValidationError):
            await service.update_skill("/skills/demo-skill", {"skill_md_url": _NEW_URL})

    repo.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_same_url_update_does_not_refetch() -> None:
    """An update that does not repoint the URL is byte-for-byte prior behavior."""
    service, repo = _service(_existing_skill())

    with patch(
        "registry.services.skill_service._validate_skill_md_url",
        new=AsyncMock(side_effect=AssertionError("must not refetch unchanged URL")),
    ):
        await service.update_skill("/skills/demo-skill", {"description": "new description"})

    persisted = repo.update.await_args.args[1]
    assert persisted == {"description": "new description"}


@pytest.mark.asyncio
async def test_transient_discovery_failure_keeps_prior_companions() -> None:
    """Discovery is best-effort; an exception must not wipe the old manifest."""
    existing = _existing_skill()
    existing.resource_manifest = SkillResourceManifest()  # prior companion set
    service, repo = _service(existing)
    integrity = ContentIntegrity(composite_hash="new-composite")

    with (
        patch(
            "registry.services.skill_service._validate_skill_md_url",
            new=AsyncMock(
                return_value={
                    "content_version": "new-version",
                    "content_updated_at": "2026-12-04T00:00:00+00:00",
                }
            ),
        ),
        patch(
            "registry.services.skill_service._discover_skill_resources",
            new=AsyncMock(side_effect=RuntimeError("transient tree API failure")),
        ),
        patch(
            "registry.services.skill_service._compute_content_integrity",
            new=AsyncMock(return_value=integrity),
        ),
    ):
        await service.update_skill("/skills/demo-skill", {"skill_md_url": _NEW_URL})

    persisted = repo.update.await_args.args[1]
    # The old companion manifest survives instead of being nulled out.
    assert persisted["resource_manifest"] == existing.resource_manifest.model_dump(mode="json")
