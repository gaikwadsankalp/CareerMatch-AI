"""Versioned preference memory. Each operation owns a fresh session transaction."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PreferenceVersion, User
from app.schemas.preferences import PreferencePatch, Preferences, PreferenceSnapshot


class UnknownUser(Exception):
    pass


def apply_patch(current: Preferences, patch: PreferencePatch) -> Preferences:
    merged = current.model_dump()
    merged.update(patch.model_dump(exclude_unset=True))
    return Preferences.model_validate(merged)


def _latest(session: Session, user_id: UUID, *, lock: bool) -> PreferenceSnapshot:
    user = select(User.id).where(User.id == user_id)
    if lock:
        user = user.with_for_update()
    if session.scalar(user) is None:
        raise UnknownUser
    latest = session.execute(
        select(PreferenceVersion.version, PreferenceVersion.prefs)
        .where(PreferenceVersion.user_id == user_id)
        .order_by(PreferenceVersion.version.desc())
        .limit(1)
    ).one_or_none()
    if latest is None:
        return PreferenceSnapshot(version=0, preferences=Preferences())
    return PreferenceSnapshot(version=latest.version, preferences=latest.prefs)


def get_latest(session: Session, user_id: UUID) -> PreferenceSnapshot:
    with session.begin():
        return _latest(session, user_id, lock=False)


def _append(
    session: Session, user_id: UUID, update: PreferencePatch, *, replace: bool
) -> PreferenceSnapshot:
    with session.begin():
        latest = _latest(session, user_id, lock=True)
        if replace:
            preferences = Preferences.model_validate(update.model_dump())
        else:
            preferences = apply_patch(latest.preferences, update)
        snapshot = PreferenceSnapshot(version=latest.version + 1, preferences=preferences)
        session.add(
            PreferenceVersion(
                user_id=user_id, version=snapshot.version, prefs=preferences.model_dump(mode="json")
            )
        )
    return snapshot


def save_preferences(
    session: Session, user_id: UUID, preferences: Preferences
) -> PreferenceSnapshot:
    """Append a complete replacement, including the first persisted snapshot."""
    return _append(session, user_id, preferences, replace=True)


def patch_preferences(
    session: Session, user_id: UUID, patch: PreferencePatch
) -> PreferenceSnapshot:
    """Apply supplied fields to the most recent committed snapshot and append it."""
    return _append(session, user_id, patch, replace=False)
