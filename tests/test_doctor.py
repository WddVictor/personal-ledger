from ledger.config import resolve_config
from ledger.doctor import run_doctor
from ledger.store import Store


def test_doctor_reports_empty_database(tmp_path):
    config = resolve_config(tmp_path)
    store = Store(config.db_path)
    store.migrate()
    problems = run_doctor(store)
    store.close()
    assert any("no imports" in problem.lower() for problem in problems)
