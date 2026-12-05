"""Disposable test application: never loaded by the normal server entrypoint."""
from app.db.session import engine
from testing.safety import assert_test_database

assert_test_database(engine, "integration")

if __name__ == "__main__":
    from app.observability.run import main
    main("testing.balancer_app:app")
