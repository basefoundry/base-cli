from __future__ import annotations

import csv
import io
import json
import unicodedata
import unittest
from unittest import mock

from base_cli.output import (
    NDJSON_SCHEMA,
    NDJSON_SCHEMA_VERSION,
    NdjsonWriter,
    OutputFormatError,
    _delimited_value,
    _fit_table_width,
    render_document,
    render_records,
    resolve_output_format,
)


class _Stream(io.StringIO):
    def __init__(self, *, terminal: bool) -> None:
        super().__init__()
        self.terminal = terminal

    def isatty(self) -> bool:
        return self.terminal


class _ClosedStream(io.StringIO):
    def isatty(self) -> bool:
        raise ValueError("stream is closed")


class _CountingSink(io.StringIO):
    """A non-buffering sink for proving large iterables are streamed."""

    def __init__(self) -> None:
        super().__init__()
        self.rows = 0

    def write(self, value: str) -> int:
        self.rows += value.count("\n")
        return len(value)


class _FlushTrackingSink(io.StringIO):
    def __init__(self) -> None:
        super().__init__()
        self.flushes = 0

    def flush(self) -> None:
        self.flushes += 1
        super().flush()

    def isatty(self) -> bool:
        return False


RECORDS = (
    {"name": "base", "path": "/work/base"},
    {"name": "demo,one", "path": "/work/demo\tone"},
)
COLUMNS = (("PROJECT", "name"), ("PATH", "path"))


class OutputTest(unittest.TestCase):
    def test_json_emitters_reject_non_finite_values_without_partial_output(self) -> None:
        invalid_record = {"nested": [{"value": float("nan")}]}
        emitters = (
            lambda stream: render_records((invalid_record,), requested_format="json", columns=(), stream=stream),
            lambda stream: render_document(invalid_record, requested_format="json", stream=stream),
            lambda stream: NdjsonWriter(stream).write(invalid_record),
        )

        for emit in emitters:
            with self.subTest(emit=emit):
                stream = io.StringIO()
                with self.assertRaises(ValueError):
                    emit(stream)
                self.assertEqual(stream.getvalue(), "")

    def test_delimited_emitters_validate_each_row_before_writing_it(self) -> None:
        records = ({"name": "valid"}, {"name": {"value": float("nan")}})
        for requested_format in ("csv", "tsv"):
            with self.subTest(format=requested_format):
                stream = io.StringIO()
                with self.assertRaises(ValueError):
                    render_records(
                        records, requested_format=requested_format, columns=(("NAME", "name"),), stream=stream
                    )
                self.assertEqual(stream.getvalue(), "valid\n")

    def test_delimited_emitters_request_the_next_record_only_after_writing_previous_row(self) -> None:
        stream = io.StringIO()

        def records():
            yield {"name": "first"}
            assert stream.getvalue() == "first\n"
            yield {"name": {"value": float("nan")}}

        with self.assertRaises(ValueError):
            render_records(records(), requested_format="tsv", columns=(("NAME", "name"),), stream=stream)

        self.assertEqual(stream.getvalue(), "first\n")

    def test_delimited_emitters_guard_spreadsheet_formulas_by_default(self) -> None:
        records = ({"name": "=SUM(A1:A2)", "path": "+cmd"}, {"name": "-10", "path": "@user"})

        for requested_format, expected in (
            ("csv", "'=SUM(A1:A2),'+cmd\n'-10,'@user\n"),
            ("tsv", "'=SUM(A1:A2)\t'+cmd\n'-10\t'@user\n"),
        ):
            with self.subTest(format=requested_format):
                stream = io.StringIO()
                render_records(records, requested_format=requested_format, columns=COLUMNS, stream=stream)
                self.assertEqual(stream.getvalue(), expected)

    def test_delimited_formula_guard_covers_ansi_prefixes_after_sanitizing(self) -> None:
        presentations = (
            ("\x1b[31m", "\x1b[0m"),
            ("\x1b]0;title\x07", ""),
            ("\x1b]0;title\x1b\\", ""),
        )
        values = ("=1+1", "+1", "-10", "@user", "雪", "ordinary,value")
        for requested_format, delimiter in (("csv", ","), ("tsv", "\t")):
            for prefix, suffix in presentations:
                for formula_guard in (True, False):
                    with self.subTest(format=requested_format, prefix=prefix, guard=formula_guard):
                        stream = io.StringIO()
                        render_records(
                            ({"name": f"{prefix}{value}{suffix}"} for value in values),
                            requested_format=requested_format,
                            columns=(("NAME", "name"),),
                            stream=stream,
                            formula_guard=formula_guard,
                        )
                        rows = list(csv.reader(io.StringIO(stream.getvalue()), delimiter=delimiter))
                        expected = [
                            [f"'{value}" if formula_guard and value[:1] in "=+-@" else value] for value in values
                        ]
                        self.assertEqual(rows, expected)

    def test_delimited_formula_guard_can_be_disabled_explicitly(self) -> None:
        stream = io.StringIO()

        render_records(
            ({"name": "=SUM(A1:A2)", "path": "@user"},),
            requested_format="csv",
            columns=COLUMNS,
            stream=stream,
            formula_guard=False,
        )

        self.assertEqual(stream.getvalue(), "=SUM(A1:A2),@user\n")

    def test_delimited_formula_guard_covers_tab_and_carriage_return_before_sanitizing(self) -> None:
        values = ("\t=SUM(A1:A2)", "\r@user")

        with mock.patch("base_cli.output._table_cell", side_effect=lambda value: value):
            guarded = [_delimited_value(value) for value in values]

        self.assertEqual(guarded, ["'\t=SUM(A1:A2)", "'\r@user"])

        stream = io.StringIO()
        render_records(
            ({"name": values[0], "path": values[1]},),
            requested_format="csv",
            columns=COLUMNS,
            stream=stream,
        )
        self.assertEqual(next(csv.reader(io.StringIO(stream.getvalue()))), ["' =SUM(A1:A2)", "' @user"])

    def test_tsv_consumes_one_pass_iterable_without_materializing(self) -> None:
        consumed = False

        def records():
            nonlocal consumed
            consumed = True
            yield {"name": "one", "path": "/tmp/one"}

        stream = _Stream(terminal=False)
        render_records(records(), requested_format="tsv", columns=COLUMNS, stream=stream)

        self.assertTrue(consumed)
        self.assertEqual(stream.getvalue(), "one\t/tmp/one\n")

    def test_large_tsv_generator_is_consumed_once(self) -> None:
        class OnePassRows:
            def __init__(self) -> None:
                self.iterations = 0

            def __iter__(self):
                self.iterations += 1
                if self.iterations > 1:
                    raise AssertionError("records were materialized and iterated twice")
                for index in range(10_000):
                    yield {"name": f"project-{index}", "path": "/tmp/project"}

        records = OnePassRows()
        stream = _CountingSink()
        render_records(records, requested_format="tsv", columns=COLUMNS, stream=stream)

        self.assertEqual(records.iterations, 1)
        self.assertEqual(stream.rows, 10_000)

    def test_terminal_table_uses_display_width_and_deterministic_truncation(self) -> None:
        stream = _Stream(terminal=True)
        render_records(
            ({"name": "\x1b[31m界界界界界\x1b[0m", "path": "line\nwith\tcontrols"},),
            requested_format="text",
            columns=COLUMNS,
            stream=stream,
            terminal_width=20,
        )

        output = stream.getvalue()
        self.assertNotIn("\x1b[", output)
        self.assertNotIn("\nwith", output)
        self.assertIn("…", output)
        self.assertLessEqual(max(len(line) for line in output.splitlines()), 20)

    def test_table_width_fitting_handles_large_widths_without_per_unit_loop(self) -> None:
        widths = [10_000_000, 9_000_000, 8_000_000, 7_000_000]
        work = [0]

        fitted = _fit_table_width(widths, terminal_width=120, _work_counter=work)

        self.assertEqual(sum(fitted), 114)
        self.assertGreaterEqual(min(fitted), 1)
        self.assertEqual(fitted, [28, 28, 29, 29])
        self.assertLessEqual(work[0], len(widths) * 3)

    def test_terminal_width_and_cell_width_validate_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "terminal_width"):
            render_records(
                RECORDS,
                requested_format="text",
                columns=COLUMNS,
                stream=_Stream(terminal=True),
                terminal_width=0,
            )
        with self.assertRaisesRegex(ValueError, "max_cell_width"):
            render_records(
                RECORDS,
                requested_format="text",
                columns=COLUMNS,
                stream=_Stream(terminal=True),
                max_cell_width=0,
            )

    def test_closed_stream_is_not_treated_as_terminal(self) -> None:
        self.assertEqual(resolve_output_format("text", stream=_ClosedStream()), "tsv")

    def test_text_is_pretty_on_terminal(self) -> None:
        stream = _Stream(terminal=True)

        render_records(RECORDS, requested_format="text", columns=COLUMNS, stream=stream, footer="2 projects.")

        self.assertEqual(
            stream.getvalue(),
            "PROJECT   PATH\nbase      /work/base\ndemo,one  /work/demo one\n\n2 projects.\n",
        )

    def test_terminal_table_honors_minimum_widths(self) -> None:
        stream = _Stream(terminal=True)

        render_records(
            ({"name": "base", "path": "/work/base"},),
            requested_format="text",
            columns=COLUMNS,
            stream=stream,
            minimum_widths=(12,),
        )

        lines = stream.getvalue().splitlines()
        path_column = lines[0].index("PATH")
        self.assertEqual(path_column, 14)
        self.assertEqual(lines[1].index("/work/base"), path_column)

    def test_terminal_table_expands_beyond_minimum_widths(self) -> None:
        stream = _Stream(terminal=True)

        render_records(
            (
                {"name": "base", "path": "/work/base"},
                {"name": "base-bash-libs", "path": "/work/base-bash-libs"},
            ),
            requested_format="text",
            columns=COLUMNS,
            stream=stream,
            minimum_widths=(12,),
        )

        lines = stream.getvalue().splitlines()
        path_column = lines[0].index("PATH")
        self.assertEqual(path_column, len("base-bash-libs") + 2)
        self.assertEqual(lines[1].index("/work/base"), path_column)
        self.assertEqual(lines[2].index("/work/base-bash-libs"), path_column)

    def test_terminal_table_rejects_excess_minimum_widths(self) -> None:
        stream = _Stream(terminal=True)

        with self.assertRaisesRegex(ValueError, "more entries than columns"):
            render_records(
                RECORDS,
                requested_format="text",
                columns=COLUMNS,
                stream=stream,
                minimum_widths=(1, 2, 3),
            )

    def test_text_is_tsv_when_redirected(self) -> None:
        stream = _Stream(terminal=False)

        render_records(RECORDS, requested_format="text", columns=COLUMNS, stream=stream, footer="ignored")

        self.assertEqual(stream.getvalue(), "base\t/work/base\ndemo,one\t/work/demo one\n")

    def test_redirected_text_sanitizes_ansi_and_control_characters(self) -> None:
        stream = _Stream(terminal=False)

        render_records(
            ({"name": "\x1b[32mbase\x1b[0m", "path": "line\nwith"},),
            requested_format="text",
            columns=COLUMNS,
            stream=stream,
            footer="ignored",
        )

        self.assertEqual(stream.getvalue(), "base\tline with\n")

    def test_csv_and_tsv_stream_rows_without_headers_or_ansi(self) -> None:
        stream = _Stream(terminal=False)

        render_records(
            ({"name": "\x1b[31mone\x1b[0m", "path": "/tmp/one"},),
            requested_format="csv",
            columns=COLUMNS,
            stream=stream,
            footer="ignored",
        )

        self.assertEqual(stream.getvalue(), "one,/tmp/one\n")

    def test_csv_quotes_cells_and_has_no_header(self) -> None:
        stream = _Stream(terminal=True)

        render_records(RECORDS, requested_format="csv", columns=COLUMNS, stream=stream, footer="ignored")

        self.assertEqual(stream.getvalue(), 'base,/work/base\n"demo,one",/work/demo one\n')

    def test_sanitizes_controls_bidi_and_tabs_before_width_and_emission(self) -> None:
        stream = _Stream(terminal=True)
        value = "safe\x00\x1b[31m\u202eexe\x1b[0m\u0085left\tright\nnext"

        render_records(
            ({"name": value, "path": "wide界"},),
            requested_format="text",
            columns=COLUMNS,
            stream=stream,
            terminal_width=80,
        )

        rows = stream.getvalue().splitlines()
        self.assertEqual(rows[1], "safe  exe left right next  wide界")
        for row in rows:
            self.assertNotIn("\t", row)
            self.assertFalse(any(unicodedata.category(character) in {"Cc", "Cf"} for character in row))

    def test_rich_receives_the_same_sanitized_rows_as_builtin_renderer(self) -> None:
        stream = _Stream(terminal=True)
        with mock.patch("base_cli.output.try_render_rich_table", return_value=True) as rich_renderer:
            render_records(
                ({"name": "left\t\u202eright\nnext", "path": "value"},),
                requested_format="text",
                columns=COLUMNS,
                stream=stream,
                rich=True,
            )

        rich_renderer.assert_called_once()
        self.assertEqual(rich_renderer.call_args.args[1], ["PROJECT", "PATH"])
        self.assertEqual(rich_renderer.call_args.args[2], [["left  right next", "value"]])

    def test_rich_receives_the_same_bounded_cells_as_builtin_renderer(self) -> None:
        stream = _Stream(terminal=True)
        with mock.patch("base_cli.output.try_render_rich_table", return_value=True) as rich_renderer:
            render_records(
                ({"name": "abcdefghij", "path": "1234567890"},),
                requested_format="text",
                columns=COLUMNS,
                stream=stream,
                terminal_width=20,
                max_cell_width=6,
                rich=True,
            )

        self.assertEqual(rich_renderer.call_args.args[1], ["PROJE…", "PATH"])
        self.assertEqual(rich_renderer.call_args.args[2], [["abcde…", "12345…"]])

    def test_delimited_controls_are_replaced_and_remain_parseable(self) -> None:
        for requested_format, delimiter in (("csv", ","), ("tsv", "\t")):
            with self.subTest(requested_format=requested_format):
                stream = _Stream(terminal=False)
                render_records(
                    ({"name": "left\t\u202eright\nnext", "path": "value"},),
                    requested_format=requested_format,
                    columns=COLUMNS,
                    stream=stream,
                )
                parsed_rows = list(csv.reader(io.StringIO(stream.getvalue()), delimiter=delimiter))
                self.assertEqual(len(parsed_rows), 1)
                parsed = parsed_rows[0]
                self.assertEqual(parsed, ["left  right next", "value"])

    def test_json_preserves_record_shape(self) -> None:
        stream = _Stream(terminal=True)

        render_records(RECORDS, requested_format="json", columns=COLUMNS, stream=stream)

        self.assertEqual(json.loads(stream.getvalue()), list(RECORDS))

    def test_ndjson_streams_versioned_records_and_flushes_each_row(self) -> None:
        stream = _FlushTrackingSink()
        render_records(
            (record for record in RECORDS),
            requested_format="ndjson",
            columns=(),
            stream=stream,
        )

        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(
            lines[0],
            {"schema_version": NDJSON_SCHEMA_VERSION, "schema": NDJSON_SCHEMA, "record": dict(RECORDS[0])},
        )
        self.assertEqual(stream.flushes, 2)

    def test_ndjson_writer_rejects_invalid_schema_and_records(self) -> None:
        stream = io.StringIO()
        with self.assertRaisesRegex(ValueError, "schema_version"):
            NdjsonWriter(stream, schema_version=0)
        writer = NdjsonWriter(stream)
        with self.assertRaisesRegex(TypeError, "mappings"):
            writer.write([("name", "invalid")])  # type: ignore[arg-type]

    def test_yaml_preserves_record_shape(self) -> None:
        import yaml

        stream = _Stream(terminal=True)

        render_records(RECORDS, requested_format="yaml", columns=COLUMNS, stream=stream)

        self.assertEqual(yaml.safe_load(stream.getvalue()), list(RECORDS))

    def test_resolve_rejects_unknown_format(self) -> None:
        with self.assertRaisesRegex(OutputFormatError, "Expected one of: text, csv, tsv, yaml, json, ndjson"):
            resolve_output_format("xml")

    def test_empty_tty_result_keeps_footer(self) -> None:
        stream = _Stream(terminal=True)

        render_records((), requested_format="text", columns=COLUMNS, stream=stream, footer="0 projects.")

        self.assertEqual(stream.getvalue(), "0 projects.\n")

    def test_render_document_unions_heterogeneous_record_columns(self) -> None:
        stream = _Stream(terminal=False)
        document = {
            "rows": [
                {"name": "one", "path": "/tmp/one"},
                {"name": "two", "extra": "only later"},
            ]
        }

        render_document(
            document,
            requested_format="csv",
            records_key="rows",
            stream=stream,
        )

        self.assertEqual(
            stream.getvalue(),
            "one,/tmp/one,\ntwo,,only later\n",
        )

    def test_render_document_tsv_includes_later_record_columns(self) -> None:
        stream = _Stream(terminal=False)
        document = {
            "rows": [
                {"name": "one"},
                {"name": "two", "status": "ready"},
            ]
        }

        render_document(
            document,
            requested_format="tsv",
            records_key="rows",
            stream=stream,
        )

        output = stream.getvalue()
        self.assertIn("one\t\n", output)
        self.assertIn("two\tready\n", output)
        self.assertIn("ready", output)

    def test_render_document_rejects_missing_or_malformed_record_collections(self) -> None:
        for document in (
            {},
            {"rows": {"name": "not-a-list"}},
            {"rows": [{"name": "ok"}, "not-a-record"]},
        ):
            with self.subTest(document=document):
                with self.assertRaisesRegex(OutputFormatError, "records_key 'rows'"):
                    render_document(
                        document,
                        requested_format="tsv",
                        records_key="rows",
                        stream=_Stream(terminal=False),
                    )
