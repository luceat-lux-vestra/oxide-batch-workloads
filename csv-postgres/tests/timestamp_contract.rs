//! #297: verify actual PostgreSQL timestamps, not only string rendering.
mod support;

#[tokio::test]
async fn timestamp_offsets_and_microseconds_roundtrip_through_workload() {
    support::migrate();
    let offset = support::unique_id_offset();
    let path = support::temp_csv("timestamp-contract");
    let input = [
        format!(
            "{},A,a@example.test,100,2026-01-01T09:00:00+09:00\n",
            offset + 1
        ),
        format!(
            "{},B,b@example.test,200,2025-12-31T19:00:00.123456-05:00\n",
            offset + 2
        ),
    ]
    .concat();
    std::fs::write(&path, input).expect("write timestamp fixture");
    let name = support::unique_name("timestamp_contract");
    let output = support::bin()
        .arg("run")
        .arg("--input")
        .arg(&path)
        .arg("--import-name")
        .arg(&name)
        .arg("--chunk-size")
        .arg("10")
        .output()
        .expect("run workload");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let pool = support::pool().await;
    let (status, _) = support::latest_execution_status(&pool, &name)
        .await
        .expect("execution");
    assert_eq!(status, "COMPLETED");
    let dates: Vec<time::OffsetDateTime> = sqlx::query_scalar(
        "SELECT created_at FROM app_business.imported_customer WHERE customer_id > $1 AND customer_id <= $2 ORDER BY customer_id"
    ).bind(offset as i64).bind((offset + 2) as i64).fetch_all(&pool).await.expect("decode timestamps");
    assert_eq!(dates.len(), 2);
    assert_eq!(dates[0], time::macros::datetime!(2026-01-01 0:00 UTC));
    assert_eq!(
        dates[1],
        time::macros::datetime!(2026-01-01 0:00:00.123456 UTC)
    );
}

async fn assert_invalid_timestamp_rolls_back_entire_chunk(invalid: &str) {
    support::migrate();
    let offset = support::unique_id_offset();
    let path = support::temp_csv("timestamp-invalid");
    std::fs::write(
        &path,
        format!(
            "{},A,a@example.test,100,2026-01-01T00:00:00Z\n{},B,b@example.test,200,{invalid}\n",
            offset + 1,
            offset + 2
        ),
    )
    .expect("write invalid timestamp fixture");
    let name = support::unique_name("invalid_timestamp");
    support::bin()
        .arg("run")
        .arg("--input")
        .arg(&path)
        .arg("--import-name")
        .arg(&name)
        .arg("--chunk-size")
        .arg("10")
        .output()
        .expect("run workload");
    let pool = support::pool().await;
    let (status, _) = support::latest_execution_status(&pool, &name)
        .await
        .expect("execution");
    assert_eq!(status, "FAILED");
    assert_eq!(
        support::business_row_count_in_range(&pool, offset, 2).await,
        0
    );
}

#[tokio::test]
async fn invalid_timestamp_rolls_back_entire_chunk() {
    assert_invalid_timestamp_rolls_back_entire_chunk("2026-02-30T00:00:00Z").await;
}

#[tokio::test]
async fn invalid_separator_is_rejected_by_import_and_verifier() {
    let invalid = "2026-01-01X00:00:00Z";
    assert_invalid_timestamp_rolls_back_entire_chunk(invalid).await;
    let path = support::temp_csv("timestamp-invalid-separator");
    std::fs::write(&path, format!("1,A,a@example.test,100,{invalid}\n"))
        .expect("write invalid separator fixture");
    let output = support::bin()
        .arg("verify")
        .arg("--input")
        .arg(&path)
        .output()
        .expect("run independent verifier");
    assert!(!output.status.success());
    assert!(
        String::from_utf8_lossy(&output.stderr).contains("source row 1: invalid created_at"),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}
