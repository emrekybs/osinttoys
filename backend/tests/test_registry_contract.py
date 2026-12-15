"""Every registered module must accept the arguments the API and CLI send."""

import importlib
from unittest.mock import MagicMock

import pytest
from module_registry import MODULE_REGISTRY


@pytest.mark.parametrize("name", sorted(MODULE_REGISTRY))
def test_module_goes_through_the_task_wrapper(name):
    # /{module} and `osinttoys scan` always pass dev_mode=...; only the
    # module_task wrapper consumes it. A bare @celery.task raises TypeError.
    mod_path, attr = MODULE_REGISTRY[name][0].rsplit(".", 1)
    task = getattr(importlib.import_module(mod_path), attr)
    run = task.run
    assert "task_wrapper" in run.__code__.co_filename or (
        "dev_mode" in run.__code__.co_varnames
    ), f"{name} rejects dev_mode"


def _section(result, key):
    return next(item[key] for item in result if key in item)


def _api(monkeypatch, *payloads):
    from modules.gitlab import gitlab_tasks

    answers = [MagicMock(status_code=200, json=lambda p=p: p) for p in payloads]
    monkeypatch.setattr(gitlab_tasks.requests, "get", MagicMock(side_effect=answers))
    return gitlab_tasks.t_gitlab


def test_gitlab_profile(monkeypatch):
    user = {"id": 7, "username": "jdoe", "name": "J Doe"}
    full = {**user, "web_url": "https://gitlab.com/jdoe", "location": "Ankara"}
    result = _api(monkeypatch, [user], full)("jdoe", dev_mode=False)
    assert result[0] == {"module": "gitlab"}
    assert {"location": "Ankara"} in _section(result, "profile")


def test_gitlab_unknown_user_is_a_warning(monkeypatch):
    result = _api(monkeypatch, [])("nobody", dev_mode=False)
    assert _section(result, "raw")[0]["status"] == "Warning"
