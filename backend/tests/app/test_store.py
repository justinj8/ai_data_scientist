from cryptography.fernet import Fernet

from adsci.app.store import WorkspaceStore
from adsci.data.databases import ConnectionConfig


def test_crud_roundtrip(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a = st.create("Retail")
    assert [w.name for w in st.list()] == ["Retail"]
    st.update(a.id, name="Retail 2025", model_key="sonnet")
    assert st.get(a.id).name == "Retail 2025" and st.get(a.id).model_key == "sonnet"
    st.delete(a.id)
    assert st.get(a.id) is None and st.list() == []


def test_password_never_plaintext(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    w = st.create("W")
    cfg = ConnectionConfig(
        engine="postgresql", host="db", database="x", username="u", password="hunter2-secret"
    )
    st.put_source(w.id, "pg", cfg)
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("adsci.db*"))
    assert b"hunter2-secret" not in raw
    [(name, back)] = st.sources(w.id)
    assert name == "pg" and back.password.get_secret_value() == "hunter2-secret"


def test_other_secret_fields_roundtrip(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    w = st.create("W")
    cfg = ConnectionConfig(engine="bigquery", project="p", credentials_json='{"private_key": "pk-secret"}')
    st.put_source(w.id, "bq", cfg)
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("adsci.db*"))
    assert b"pk-secret" not in raw
    [(_, back)] = st.sources(w.id)
    assert back.credentials_json.get_secret_value() == '{"private_key": "pk-secret"}'


def test_blobs_and_copy(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a, b = st.create("A"), st.create("B")
    st.save_messages(a.id, [{"role": "user", "parts": [], "provider_state": {"k": 1}}])
    st.put_question(a.id, "q1", {"id": "q1", "question": "hi"})
    st.save_insights(a.id, [{"id": "i2"}, {"id": "i1"}])
    st.put_briefing(a.id, "fp", {"headline": "h"})
    st.copy_rows(a.id, b.id)
    assert st.load_messages(b.id)[0]["provider_state"] == {"k": 1}
    assert [i["id"] for i in st.insights(b.id)] == ["i2", "i1"]
    assert st.briefing(b.id) == ("fp", {"headline": "h"})
    assert st.questions(b.id) == [{"id": "q1", "question": "hi"}]


def test_copy_includes_sources_and_is_independent(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a, b = st.create("A"), st.create("B")
    st.put_source(a.id, "pg", ConnectionConfig(engine="postgresql", host="db", password="pw-1"))
    st.copy_rows(a.id, b.id)
    [(name, back)] = st.sources(b.id)
    assert name == "pg" and back.password.get_secret_value() == "pw-1"
    st.delete_source(a.id, "pg")
    assert st.sources(a.id) == [] and len(st.sources(b.id)) == 1


def test_questions_keep_creation_order_and_upsert(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    w = st.create("W")
    st.put_question(w.id, "q1", {"id": "q1", "v": 1})
    st.put_question(w.id, "q2", {"id": "q2", "v": 1})
    st.put_question(w.id, "q1", {"id": "q1", "v": 2})
    assert [q["id"] for q in st.questions(w.id)] == ["q1", "q2"]
    assert st.questions(w.id)[0]["v"] == 2


def test_save_replaces_and_delete_cascades(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    w = st.create("W")
    st.save_messages(w.id, [{"n": 1}, {"n": 2}])
    st.save_messages(w.id, [{"n": 3}])
    assert st.load_messages(w.id) == [{"n": 3}]
    st.put_question(w.id, "q", {"id": "q"})
    st.put_source(w.id, "pg", ConnectionConfig(engine="postgresql", host="db"))
    st.put_briefing(w.id, "fp", {})
    st.delete(w.id)
    for table in ("messages", "questions", "sources", "briefings", "insights"):
        assert st._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_list_orders_by_updated_desc_and_touch(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a = st.create("A")
    st.create("B")
    assert [w.name for w in st.list()] == ["B", "A"]
    st.touch(a.id)
    assert [w.name for w in st.list()] == ["A", "B"]


def test_wal_mode_and_prefs(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    assert st._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert st.get_pref("ai_briefing", True) is True
    st.set_pref("ai_briefing", False)
    assert st.get_pref("ai_briefing", True) is False
