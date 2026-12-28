# Command protocol and NDJSON

`COMMAND_PROTOCOL_V1` is a supported, frozen wire format for small,
schema-defined exchanges with consumers that cannot depend on a JSON parser.
Use the existing NDJSON contract for new records that need numbers, lists,
nested objects, or incremental consumption.

| Choose | Suitable records | Consumer requirements |
| --- | --- | --- |
| `COMMAND_PROTOCOL_V1` | A bounded set of declared string and boolean fields; null only where the registered field is nullable | A reader for the existing LF-delimited framing, type markers and hex-encoded UTF-8 string payloads |
| NDJSON | JSON-compatible records with numbers, lists and nested objects, or a large stream | A JSON parser and validation of the versioned record envelope |
| JSON lifecycle output | One command success/error result | A JSON parser for the lifecycle envelope and the command's exit status |

## Frozen V1 contract

Frozen means the existing framing and string/boolean value model remain
supported; this release adds no new V1 types, framing version or streaming
decoder. Consumer-owned record schemas can still define record types and
fields within that existing model.

A V1 schema declares each field through `FieldSpec`, using `string` or
`boolean` and its nullability. The `STRING`, `BOOLEAN` and
`NULLABLE_STRING` constants cover common declarations. A number or timestamp
placed in a string field remains a string: the format does not assign it a
numeric or timestamp type. Lists and nested objects are outside the V1 value
model.

The codec enforces LF framing, the registered fields and types, record counts
and terminators. String payloads use hex-encoded UTF-8 and reject NUL.
`loads_records()` takes a complete payload and materializes its decoded list;
the 1,000,000-record limit is a maximum, not a memory guarantee or a streaming
API. Prefer NDJSON when records need to be produced or consumed incrementally.

The [decoded-frame schema](schemas/v1/command-protocol.schema.json) describes
the envelope and record containers. It is not a replacement for the codec and
the consumer's registered field schema. Wire validity, exact field membership,
types and nullability must still be checked by the protocol boundary.

Freezing V1 does not deprecate its existing APIs or schedule their removal.
Any future removal or incompatible contract follows the
[API stability and deprecation policy](api-stability.md).

## Richer records through NDJSON

`NdjsonWriter` emits and flushes one complete versioned JSON record at a
time:

```python
import sys
from base_cli.output import NdjsonWriter

writer = NdjsonWriter(sys.stdout)
writer.write(
    {
        "count": 3,
        "duration_ms": 12.5,
        "tags": ["ready"],
        "details": {"ok": True},
    }
)
```

The envelope uses `schema_version: 1`, `schema: "base-cli.record"` and the
caller's mapping under `record`. The writer validates strict JSON before
writing, so NaN, Infinity or a non-JSON value cannot leave half of a JSON line.
The consumer still owns domain field definitions, units, timestamp string
conventions, redaction and its record-level compatibility policy.

NDJSON is a stream of records, not a final lifecycle success envelope.
Diagnostics and command failure remain on stderr and the exit-code boundary;
use [JSON lifecycle output](json-contracts.md) when the consumer needs one
success/error document. See [output contracts](output-contracts.md) for
streaming, flushing and redaction boundaries.

## Migrating a consumer

Keep an existing V1 output path compatible for its current readers. Add or
select an explicit NDJSON output path when the records need richer types;
do not silently change the bytes expected by a V1 reader.

Move domain values into their intended JSON types and verify the envelope,
domain schema and exit behavior with the receiving consumer. A V1 reader must
be deliberately updated to parse NDJSON; changing a header or stringifying a
nested object does not make the formats interchangeable.
