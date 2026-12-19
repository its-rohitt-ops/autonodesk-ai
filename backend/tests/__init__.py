"""Test package for the CloudDesk backend.

Test-local helpers live next to the tests that use them rather than in a
shared ``__init__``: ``backend/tests/conftest.py`` pins the offline
environment, and ``backend/tests/unit/test_entities.py`` builds its own
file-backed SQLite engine.
"""