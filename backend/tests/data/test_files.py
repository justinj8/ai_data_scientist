import codecs
import threading
import time

import openpyxl
import pandas as pd
import pytest

from adsci.data.files import FileDataSource, load_csv, load_xlsx

from .conftest import SAMPLE


def test_semicolon_latin1_thousands_mixed_dates(messy_dir):
    df, warnings = load_csv(messy_dir / "messy_semicolon_latin1.csv")
    assert list(df.columns) == ["Region", "Revenue", "Order Date"]
    assert df["Region"].iloc[0] == "Zürich"
    assert df["Revenue"].dtype.kind == "f"
    assert df["Revenue"].iloc[0] == 1234.5
    assert df["Revenue"].iloc[2] == 12000.25
    assert str(df["Order Date"].dtype).startswith("datetime64")


def test_utf8_bom(messy_dir):
    df, _ = load_csv(messy_dir / "bom.csv")
    assert list(df.columns) == ["id", "value"]


def test_xlsx_title_rows_empty_sheet_dupes(messy_dir):
    sheets = load_xlsx(messy_dir / "messy.xlsx")
    assert set(sheets) == {"Data", "Notes"}  # empty "Scratch" skipped
    df, _ = sheets["Notes"]
    assert list(df.columns)[:2] == ["Item", "Item_2"]  # header found at row 3, dupes suffixed
    assert len(df) == 2


def test_file_source_xlsx_tables_and_warnings(tmp_path, messy_dir):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    reports = src.add_file(messy_dir / "messy.xlsx")
    assert {r.table for r in reports} == {"messy__data", "messy__notes"}
    assert any("Scratch" in w for r in reports for w in r.warnings)
    notes = next(t for t in src.schema() if t.name == "messy__notes")
    assert [c.name for c in notes.columns][:2] == ["item", "item_2"]
    assert notes.columns[0].original_name == "Item"


def test_file_source_roundtrip_sample(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    reports = src.add_file(SAMPLE / "retail_workbook.xlsx")
    assert {r.table for r in reports} >= {
        "retail_workbook__orders_2025",
        "retail_workbook__targets",
        "retail_workbook__notes",
    }
    df = src.query("select count(*) as n from retail_workbook__targets")
    assert df["n"][0] > 0
    t = next(t for t in src.schema() if t.name == "retail_workbook__targets")
    assert all(c.original_name for c in t.columns)
    assert t.row_count == df["n"][0]


def test_csv_table_name_and_query_limit(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    [report] = src.add_file(SAMPLE / "orders.csv")
    assert report.table == "orders" and report.rows > 70000
    assert len(src.query("select * from orders", limit=25)) == 25
    assert src.dialect == "duckdb" and src.kind == "file"


def test_reloading_same_file_replaces_table(tmp_path, messy_dir):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    src.add_file(messy_dir / "bom.csv")
    src.add_file(messy_dir / "bom.csv")
    assert [t.name for t in src.schema()] == ["bom"]


def test_file_source_query_is_guarded(tmp_path, messy_dir):
    import pytest

    from adsci.data.sql_guard import UnsafeSQLError

    src = FileDataSource("files", tmp_path / "s.duckdb", row_limit=1)
    src.add_file(messy_dir / "bom.csv")
    with pytest.raises(UnsafeSQLError):
        src.query("drop table bom")
    assert len(src.query("select * from bom")) == 1  # default row limit applied


def test_query_limit_can_exceed_default_up_to_max(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb", row_limit=10, max_limit=100)
    src.add_file(SAMPLE / "customers.csv")
    assert len(src.query("select * from customers")) == 10
    assert len(src.query("select * from customers", limit=50)) == 50
    assert len(src.query("select * from customers", limit=10_000)) == 100


def test_duckdb_cannot_read_host_files_even_unguarded(tmp_path):
    import duckdb
    import pytest

    secret = tmp_path / "secret.csv"
    secret.write_text("password\nhunter2\n")
    src = FileDataSource("files", tmp_path / "s.duckdb")
    with pytest.raises(duckdb.Error):
        src._con.execute(f"select * from '{secret}'").fetchall()


def _csv(tmp_path, text):
    p = tmp_path / "d.csv"
    p.write_text(text)
    return p


def test_day_first_dates_parsed_consistently(tmp_path):
    df, _ = load_csv(_csv(tmp_path, "d,v\n03/04/2024,1\n13/04/2024,2\n25/12/2024,3\n"))
    assert [str(x.date()) for x in df["d"]] == ["2024-04-03", "2024-04-13", "2024-12-25"]


def test_ambiguous_slash_dates_default_to_month_first_with_warning(tmp_path):
    df, warns = load_csv(_csv(tmp_path, "d,v\n03/04/2024,1\n05/06/2024,2\n"))
    assert str(df["d"].iloc[0].date()) == "2024-03-04"
    assert any("month/day" in w for w in warns)


def test_fractions_and_codes_are_not_dates(tmp_path):
    df, _ = load_csv(_csv(tmp_path, "ratio,code\n3/4,1-2\n1/2,3-4\n5/8,2-9\n"))
    assert df["ratio"].tolist() == ["3/4", "1/2", "5/8"] and df["code"].tolist() == ["1-2", "3-4", "2-9"]


def test_unparseable_dates_are_reported(tmp_path):
    rows = "\n".join(f"2024-01-{d:02d},{d}" for d in range(1, 21)) + "\nnot a date,21\n"
    df, warns = load_csv(_csv(tmp_path, "d,v\n" + rows))
    assert str(df["d"].dtype).startswith("datetime64") and df["d"].isna().sum() == 1
    assert any("1 value" in w and "d" in w for w in warns)


def test_xlsx_title_above_numeric_year_headers(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rev"
    ws["A1"] = "Revenue by year"
    ws.append(["region", 2022, 2023, 2024])
    ws.append(["West", 10, 11, 12])
    ws.append(["East", 9, 10, 11])
    wb.save(tmp_path / "rev.xlsx")
    df, warns = load_xlsx(tmp_path / "rev.xlsx")["Rev"]
    assert list(df.columns) == ["region", "2022", "2023", "2024"] and len(df) == 2
    assert any("title row" in w for w in warns)


def test_runaway_duckdb_query_times_out(tmp_path):
    import time

    import pytest

    src = FileDataSource("files", tmp_path / "s.duckdb", timeout_s=1)
    t0 = time.monotonic()
    with pytest.raises(TimeoutError, match="timed out"):
        src.query("select count(*) from range(100000000000) a, range(100000000000) b")
    assert time.monotonic() - t0 < 10
    assert len(src.query("select 1 as x")) == 1  # the connection is still usable


def test_reads_do_not_wait_for_the_write_lock(tmp_path):
    """Chat SQL and schema listings run on their own cursors: a writer holding the lock (a snapshot write, a
    combined save) doesn't hold them up, and they see the last committed state."""
    import threading

    src = FileDataSource("files", tmp_path / "s.duckdb")
    src._store("t", "t.csv", pd.DataFrame({"a": [1, 2, 3]}), [])
    held, release = threading.Event(), threading.Event()

    def writer() -> None:
        with src.lock:
            held.set()
            release.wait(10)

    t = threading.Thread(target=writer)
    t.start()
    try:
        assert held.wait(5)
        done: dict = {}
        reader = threading.Thread(target=lambda: done.update(rows=src.query("SELECT sum(a) AS s FROM t"),
                                                             tables=src.schema()))
        reader.start()
        reader.join(5)
        assert not reader.is_alive(), "a read waited for the write lock"
        assert int(done["rows"]["s"][0]) == 6
        assert [(i.name, i.row_count, i.original_name) for i in done["tables"]] == [("t", 3, "t.csv")]
    finally:
        release.set()
        t.join()
        src.close()


def test_a_timeout_stops_only_its_own_query(tmp_path):
    import threading
    import time

    src = FileDataSource("files", tmp_path / "s.duckdb", timeout_s=1)
    out: dict = {}

    def run_slow() -> None:
        try:
            src.query("SELECT count(*) FROM range(100000000000) a, range(100000000000) b")
        except TimeoutError:
            out["slow"] = "timed out"

    t = threading.Thread(target=run_slow)
    t.start()
    time.sleep(0.3)
    assert int(src.query("SELECT 41 + 1 AS x")["x"][0]) == 42  # runs alongside, and isn't the one interrupted
    t.join(20)
    assert out.get("slow") == "timed out"
    src.close()


def test_add_file_after_schema(tmp_path):
    # schema() counts rows; an unfetched count result used to block the next upload's register() in DuckDB 2.
    src = FileDataSource("files", tmp_path / "s.duckdb")
    (tmp_path / "a.csv").write_text("x\n1\n2\n")
    (tmp_path / "b.csv").write_text("y\n3\n")
    src.add_file(tmp_path / "a.csv")
    assert [t.row_count for t in src.schema()] == [2]
    src.add_file(tmp_path / "b.csv")
    assert {t.name: t.row_count for t in src.schema()} == {"a": 2, "b": 1}


def test_snap_combined_and_temp_objects_stay_out_of_the_files_listing(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    src.add_file(SAMPLE / "customers.csv")
    schemas = {r[0] for r in src.execute("SELECT schema_name FROM information_schema.schemata")}
    assert {"snap", "combined"} <= schemas  # created on open
    src.execute('CREATE TABLE snap."db__orders__abc" AS SELECT 1 AS a')
    src.execute('CREATE VIEW combined."x" AS SELECT 1 AS a')
    src.execute('CREATE TEMP TABLE "preview_k" AS SELECT 1 AS a')
    assert [t.name for t in src.schema()] == ["customers"]
    src.close()
    reopened = FileDataSource("files", tmp_path / "s.duckdb")  # ensure_schemas is idempotent
    assert [t.name for t in reopened.schema()] == ["customers"]
    reopened.close()


def test_leading_zero_codes_stay_text(tmp_path):
    from adsci.data.files import _coerce_types

    df = pd.DataFrame({"zip": ["02134", "10001", "00501"], "amount": ["1,200", "0.5", "30"]})
    out, _ = _coerce_types(df)
    assert out["zip"].tolist() == ["02134", "10001", "00501"]
    assert out["amount"].tolist() == [1200.0, 0.5, 30.0]


def test_coerce_date_columns_parses_text_dates():
    from adsci.data.files import coerce_date_columns

    df = pd.DataFrame({"d": [f"2024-01-0{i}" for i in range(1, 10)], "name": list("abcdefghi")})
    coerce_date_columns(df)
    assert pd.api.types.is_datetime64_any_dtype(df["d"]) and not pd.api.types.is_datetime64_any_dtype(df["name"])


# --- encodings and large files -------------------------------------------------------------------------------


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_utf16_csv_with_bom(tmp_path, encoding):
    p = tmp_path / "unicode.csv"
    text = "city,amount\nZürich,1\nKöln,2\n"
    p.write_bytes((codecs.BOM_UTF16_BE + text.encode("utf-16-be")) if encoding == "utf-16-be" else text.encode("utf-16"))
    df, warns = load_csv(p)
    assert list(df.columns) == ["city", "amount"]
    assert df["city"].tolist() == ["Zürich", "Köln"] and df["amount"].tolist() == [1, 2]
    assert "Read with utf-16 encoding." in warns


def test_encoding_is_sniffed_from_the_head_and_falls_back_on_a_late_bad_byte(tmp_path, monkeypatch):
    import adsci.data.files as files_mod

    monkeypatch.setattr(files_mod, "SNIFF_BYTES", 64)
    p = tmp_path / "late.csv"
    p.write_bytes(b"name,n\n" + b"plain,1\n" * 50 + "café,2\n".encode("cp1252"))
    df, warns = load_csv(p)
    assert df["name"].iloc[-1] == "café" and "Read with cp1252 encoding." in warns


def test_tsv_and_txt_files(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    (tmp_path / "a.tsv").write_text("x\ty\n1\ta,b\n2\tc\n")
    (tmp_path / "b.txt").write_text("p|q\n1|2\n3|4\n")
    assert [r.table for r in src.add_file(tmp_path / "a.tsv")] == ["a"]
    assert [r.table for r in src.add_file(tmp_path / "b.txt")] == ["b"]
    assert src.query("select y from a order by x")["y"].tolist() == ["a,b", "c"]
    assert src.query("select q from b order by p")["q"].tolist() == [2, 4]


# --- workbooks -----------------------------------------------------------------------------------------------


def _workbook(path, sheets: dict[str, list[list]]):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    wb.save(path)


def test_columns_without_a_header_cell_are_kept(tmp_path):
    p = tmp_path / "wide.xlsx"
    _workbook(p, {"S": [["a", "b", "c", None], [1, 2, 3, None, 5], [4, 5, 6]]})
    df, warns = load_xlsx(p)["S"]
    assert list(df.columns) == ["a", "b", "c", "column_4", "column_5"]
    assert df["column_5"].iloc[0] == 5 and pd.isna(df["column_5"].iloc[1])
    assert any("2 column(s) had data but no header" in w and "column_4, column_5" in w for w in warns)


def test_xlsm_is_read_like_xlsx(tmp_path):
    p = tmp_path / "macro.xlsm"
    _workbook(p, {"Data": [["a"], [1]]})
    src = FileDataSource("files", tmp_path / "s.duckdb")
    assert [r.table for r in src.add_file(p)] == ["macro__data"]


def test_reupload_drops_sheets_that_are_gone(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    _workbook(tmp_path / "book.xlsx", {"Keep": [["a"], [1]], "Gone": [["b"], [2]]})
    (tmp_path / "book_x.csv").write_text("z\n1\n")
    src.add_file(tmp_path / "book.xlsx")
    src.add_file(tmp_path / "book_x.csv")  # a different upload, not a sheet of the workbook
    _workbook(tmp_path / "book.xlsx", {"Keep": [["a"], [1]]})
    reports = src.add_file(tmp_path / "book.xlsx")
    assert {t.name for t in src.schema()} == {"book__keep", "book_x"}
    assert any("book__gone" in w for w in reports[0].warnings)


# --- load stamps ---------------------------------------------------------------------------------------------


def test_each_upload_is_stamped(tmp_path):
    src = FileDataSource("files", tmp_path / "s.duckdb")
    (tmp_path / "t.csv").write_text("a\n1\n")
    src.add_file(tmp_path / "t.csv")
    [first] = src.schema()
    src.add_file(tmp_path / "t.csv")  # same rows again
    [second] = src.schema()
    assert first.loaded_at is not None and second.loaded_at > first.loaded_at
    assert first.row_count == second.row_count


def test_a_meta_table_without_stamps_gets_the_column(tmp_path):
    import duckdb

    db = tmp_path / "old.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE _adsci_tables (table_name TEXT, original_name TEXT)")
    con.execute("CREATE TABLE _adsci_columns (table_name TEXT, column_name TEXT, original_name TEXT)")
    con.execute("CREATE TABLE t AS SELECT 1 AS a")
    con.execute("INSERT INTO _adsci_tables VALUES ('t', 't.csv')")
    con.close()
    src = FileDataSource("files", db)
    [t] = src.schema()
    assert t.original_name == "t.csv" and t.loaded_at is None
    (tmp_path / "u.csv").write_text("b\n2\n")
    src.add_file(tmp_path / "u.csv")
    assert {x.name: x.loaded_at is not None for x in src.schema()} == {"t": False, "u": True}


def test_close_waits_for_a_read_in_flight(tmp_path):
    src = FileDataSource("files", tmp_path / "f.duckdb")
    started, out = threading.Event(), {}

    def slow_read():
        with src.reader() as cur:
            started.set()
            time.sleep(0.3)
            out["n"] = cur.execute("SELECT 42").fetchall()[0][0]

    t = threading.Thread(target=slow_read)
    t.start()
    started.wait()
    src.close()  # used to fail: DuckDB refuses to close a connection whose cursor is busy
    t.join()
    assert out["n"] == 42
