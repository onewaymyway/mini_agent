"""Test catalog.append_knowledge_event _line_count self-healing semantics.

Covers four scenarios:
  A. Normal path: cached == actual lines -> behavior matches old implementation
  B. Stale cache: cached < actual lines -> self-heal to actual lines (ot_125 core fix)
  C. Ahead cache: cached > actual lines -> retain cached value, avoid line number regression
  D. No index: index_path=None -> fall back to actual line count
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mini_agent.perception.catalog import append_knowledge_event  # noqa: E402


def make_record(i):
    return {
        "ts": 1797492761.0 + i,
        "ts_str": "2026-12-17 00:00:00",
        "entry_id": f"kn_{i:03d}",
        "event_type": "created",
        "category": "000",
        "entity_ids": [],
        "detail": f"probe {i}",
    }


def run_case(name, jsonl_lines, cached_count, expect_line_no):
    """Returns (actual line_no used, whether it matches expectation)"""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        jsonl = td / "knowledge_timeline.jsonl"
        idx = td / "knowledge_timeline_index.json"

        # Pre-populate jsonl content
        with jsonl.open("w", encoding="utf-8") as f:
            for i in range(jsonl_lines):
                f.write(json.dumps(make_record(i), ensure_ascii=False) + "\n")

        # Pre-populate index (with _line_count)
        index = {"_line_count": cached_count} if cached_count is not None else {}
        idx.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

        # Append a new event
        append_knowledge_event(
            jsonl,
            entry_id="kn_new",
            event_type="created",
            category="000",
            entity_ids=[],
            detail="new event",
            index_path=idx,
        )

        # Read back _line_count written to index, infer line_no used this time
        after = json.loads(idx.read_text(encoding="utf-8"))
        used = after.get("_line_count")
        # New written line_no = old _line_count - 1 (because append increments by 1)
        # Safer: directly check jsonl last line position
        real_lines = sum(1 for line in jsonl.open(encoding="utf-8") if line.strip())
        ok = (used == expect_line_no)
        print(f"[{name}] jsonl_before={jsonl_lines} cached={cached_count} "
              f"-> used_line_no={used} expect={expect_line_no} "
              f"jsonl_after={real_lines} {'PASS' if ok else 'FAIL'}")
        return used, ok


def test_normal_path():
    """A. Normal path: cached 5 == actual 5 lines -> line_no=5, after append cache 6"""
    used, ok = run_case("A_normal", 5, 5, 6)
    assert ok, f"Expected line_no=6, got {used}"


def test_stale_cache():
    """B. Stale cache: cached 2 < actual 5 lines -> self-heal to max(2,5)=5, after append cache 6"""
    used, ok = run_case("B_stale_cache", 5, 2, 6)
    assert ok, f"Expected line_no=6, got {used}"


def test_ahead_cache():
    """C. Ahead cache: cached 99 > actual 5 lines -> retain 99, after append cache 100"""
    used, ok = run_case("C_ahead_cache", 5, 99, 100)
    assert ok, f"Expected line_no=100, got {used}"


def test_no_index_key():
    """D. No _line_count key: fall back to actual line count 5 -> after append 6"""
    used, ok = run_case("D_no_key", 5, None, 6)
    assert ok, f"Expected line_no=6, got {used}"


def test_jsonl_with_empty_lines():
    """E. Additional: jsonl contains empty lines -> should count only non-empty lines"""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        jsonl = td / "knowledge_timeline.jsonl"
        idx = td / "knowledge_timeline_index.json"

        # Write 3 real records + 2 empty lines
        with jsonl.open("w", encoding="utf-8") as f:
            for i in range(3):
                f.write(json.dumps(make_record(i), ensure_ascii=False) + "\n")
            f.write("\n")  # empty line
            f.write("\n")  # another empty line

        index = {"_line_count": 3}
        idx.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

        append_knowledge_event(
            jsonl,
            entry_id="kn_new",
            event_type="created",
            category="000",
            entity_ids=[],
            detail="new event",
            index_path=idx,
        )

        after = json.loads(idx.read_text(encoding="utf-8"))
        used = after.get("_line_count")
        # Should count 3 non-empty lines, append makes 4
        assert used == 4, f"Expected line_no=4 with empty lines ignored, got {used}"


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))