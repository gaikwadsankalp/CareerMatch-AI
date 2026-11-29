def get_session():
    from app.db.session import get_session as database_session

    yield from database_session()
