import pytest


@pytest.fixture(scope="session")
def django_example():
    django = pytest.importorskip("django")
    settings = pytest.importorskip("django.conf").settings
    if settings.configured:
        pytest.skip("Run standalone examples without preconfigured settings")
    settings.configure(DATABASES={
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
    })
    django.setup()


# The downstream project runs from an independent copy against the installed wheel.
collect_ignore = ["order/project"]
