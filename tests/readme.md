# `tests/` – Unit & Integration Tests

This directory contains all **unit and integration tests**, organized by service or app. Use this structure to ensure easier test maintenance.

## 📁 Subfolders

### `tests/jobs/`
Tests for:
- ETL scripts
- Data fetching and processing jobs

### `tests/apis/`
Tests for:
- API endpoints (FastAPI or Django Ninja)
- Authentication, permissions, and business logic

### `tests/dashboard/`
Tests for:
- Django views
- Forms and templates
- Models and admin configuration

## 🧪 Test Runners

You can use any of the following (depending on the project setup):
- [`pytest`](https://docs.pytest.org/)
- Python's built-in `unittest`
- Django's native test runner (`manage.py test`)

---

✅ _Aim for high coverage of critical paths. Use fixtures or mocks for external services and databases when appropriate._
