//! UTC RFC 3339 representation used by the CSV input identity and digest.
//! Preserve the historical +00:00 spelling and 0/3/6/9 fraction widths.
use time::{format_description::well_known::Rfc3339, OffsetDateTime, UtcOffset};

pub fn parse(value: &str) -> Result<OffsetDateTime, &'static str> {
    // The time parser consumes a separator byte without validating its value.
    // Preserve the accepted date/time separators; reject malformed input.
    if !matches!(value.as_bytes().get(10), Some(b'T' | b't' | b' ')) {
        return Err("invalid RFC3339 date/time separator");
    }
    // time's RFC3339 parser can normalize leap seconds to 59.999999999.
    // Reject them explicitly rather than silently changing the instant.
    if value
        .as_bytes()
        .get(17..19)
        .is_some_and(|seconds| seconds == b"60")
    {
        return Err("leap-second timestamps are not supported");
    }
    let instant =
        OffsetDateTime::parse(value, &Rfc3339).map_err(|_| "invalid RFC3339 timestamp")?;
    let utc = instant
        .checked_to_offset(UtcOffset::UTC)
        .ok_or("UTC timestamp outside supported range")?;
    if !(0..=9999).contains(&utc.year()) {
        return Err("UTC timestamp outside RFC3339 year range");
    }
    Ok(utc)
}

pub fn canonical(value: OffsetDateTime) -> String {
    // All values from the parser and PostgreSQL timestamptz decoder are UTC.
    // Normalize explicitly to preserve the historical digest spelling.
    let value = value.to_offset(UtcOffset::UTC);
    let ns = value.nanosecond();
    let fraction = if ns == 0 {
        String::new()
    } else if ns.is_multiple_of(1_000_000) {
        format!(".{:03}", ns / 1_000_000)
    } else if ns.is_multiple_of(1_000) {
        format!(".{:06}", ns / 1_000)
    } else {
        format!(".{ns:09}")
    };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}{fraction}+00:00",
        value.year(),
        value.month() as u8,
        value.day(),
        value.hour(),
        value.minute(),
        value.second()
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn historical_timestamp_spelling_and_offsets() -> Result<(), &'static str> {
        for (input, expected) in [
            ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00+00:00"),
            ("2026-01-01t00:00:00Z", "2026-01-01T00:00:00+00:00"),
            ("2026-01-01 00:00:00Z", "2026-01-01T00:00:00+00:00"),
            ("2026-01-01T09:00:00+09:00", "2026-01-01T00:00:00+00:00"),
            ("2025-12-31T19:00:00-05:00", "2026-01-01T00:00:00+00:00"),
            ("2026-01-01T00:00:00.1Z", "2026-01-01T00:00:00.100+00:00"),
            (
                "2026-01-01T00:00:00.1234Z",
                "2026-01-01T00:00:00.123400+00:00",
            ),
            (
                "2026-01-01T00:00:00.123456789Z",
                "2026-01-01T00:00:00.123456789+00:00",
            ),
        ] {
            let parsed = parse(input)?;
            assert_eq!(canonical(parsed), expected);
            assert_eq!(parse(expected)?, parsed);
        }
        Ok(())
    }

    #[test]
    fn malformed_or_unrepresentable_timestamps_rejected() {
        for input in [
            "2026-02-30T00:00:00Z",
            "2026-01-01X00:00:00Z",
            "2026-01-01_00:00:00Z",
            "2026-01-01\t00:00:00Z",
            "2026-01-01é00:00:00Z",
            "2026-01-01",
            "2026-01-01T00:00:00",
            "2016-12-31T23:59:60Z",
            "0000-01-01T00:00:00+01:00",
            "not-a-date",
        ] {
            assert!(parse(input).is_err(), "unexpectedly accepted {input}");
        }
    }
}
