"""The login check must not hold up the server or a database connection (a load test finding)."""

import inspect
import uuid

from fastapi.security import HTTPAuthorizationCredentials

from app.auth import get_current_user


def test_the_login_check_runs_off_the_event_loop():
    # An async dependency doing a database query blocks every request while the pool is full.
    assert not inspect.iscoroutinefunction(get_current_user)


def test_the_login_check_hands_its_connection_back(db_session):
    token = HTTPAuthorizationCredentials(scheme="Bearer", credentials=str(uuid.uuid4()))

    user = get_current_user(creds=token, db=db_session)

    assert user.id == token.credentials and not db_session.in_transaction()
