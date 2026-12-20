//! Prove that the source ShareLock covers actual cursor and paging work on
//! the separately connected reader, not merely digest computation.
//!
//! A test-owned downstream table lock parks the real job at its first
//! projection write while leaving its source guard free to engage. The
//! test observes both exact lock states before the timed source INSERT.

mod support;

use std::process::Child;
use std::time::{Duration, Instant};

use sqlx::PgPool;

struct RunningJob(Child);

impl Drop for RunningJob {
    fn drop(&mut self) {
        if !matches!(self.0.try_wait(), Ok(Some(_))) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
}

async fn wait_for_guard_and_blocked_writer(
    pool: &PgPool,
    application_name: &str,
    keeper_pid: i32,
    child: &mut Child,
) {
    let deadline = Instant::now() + Duration::from_secs(15);
    loop {
        // The direct source guard retains this tag. The writer is on a
        // separate framework-managed backend. In this serial, disposable DB
        // require the actual workload INSERT and our keeper PID, not
        // merely another session with the expected lock mode.
        let reached: bool = sqlx::query_scalar(
            "SELECT EXISTS (                  SELECT 1 FROM pg_locks l JOIN pg_stat_activity a USING (pid)                  WHERE a.application_name = $1 AND a.datname = current_database()                    AND l.relation = 'app_source.source_customer'::regclass                    AND l.mode = 'ShareLock' AND l.granted              ) AND EXISTS (                  SELECT 1 FROM pg_locks l JOIN pg_stat_activity a USING (pid)                  WHERE a.datname = current_database() AND a.usename = current_user                    AND a.state = 'active'                    AND a.query ~ '^[[:space:]]*INSERT INTO app_business[.]customer_projection[[:space:]]*[(]'                    AND l.relation = 'app_business.customer_projection'::regclass                    AND l.mode = 'RowExclusiveLock' AND NOT l.granted                    AND $2 = ANY(pg_blocking_pids(l.pid))              )",
        )
        .bind(application_name)
        .bind(keeper_pid)
        .fetch_one(pool)
        .await
        .expect("query the test job's source guard and projection wait");
        if reached {
            eprintln!(
                "verified {application_name}: held source ShareLock and projection wait blocked by keeper {keeper_pid}"
            );
            return;
        }
        assert!(
            child.try_wait().expect("inspect background job").is_none(),
            "background job exited before holding its source guard and waiting on projection"
        );
        assert!(
            Instant::now() < deadline,
            "never saw the background job hold the source guard while blocked by the test keeper"
        );
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
}

async fn attempt_conflicting_insert(pool: &PgPool, customer_id: i64) -> Result<(), sqlx::Error> {
    let mut tx = pool.begin().await.expect("begin probe transaction");
    sqlx::query("SET LOCAL lock_timeout = '800ms'")
        .execute(&mut *tx)
        .await
        .expect("set local lock_timeout on probe transaction");
    let result = sqlx::query(
        "INSERT INTO app_source.source_customer (customer_id, full_name, is_active, balance_cents)          VALUES ($1, 'source-stability-probe', true, 0)",
    )
    .bind(customer_id)
    .execute(&mut *tx)
    .await;
    tx.rollback().await.expect("roll back source INSERT probe");
    result.map(|_| ())
}

async fn source_write_waits_for_guard(reader: &str, size_flag: &str, seed: u64) {
    support::migrate();
    support::reset();
    let pool = support::pool().await;
    let dataset = support::seed(support::SeedOptions { rows: 20_000, seed });
    let import_name = support::unique_name("source_stability");

    // SHARE conflicts with the projection INSERT's RowExclusiveLock. It
    // neither takes nor blocks the job's ShareLock on the separate source.
    let mut keeper = pool.begin().await.expect("start downstream keeper");
    sqlx::query("LOCK TABLE app_business.customer_projection IN SHARE MODE")
        .execute(&mut *keeper)
        .await
        .expect("hold downstream projection lock");
    let keeper_pid: i32 = sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(&mut *keeper)
        .await
        .expect("read the exact keeper backend PID");

    // Tag the direct SQLx source-guard connection. OxideBatch assigns
    // its own startup name to writer connections; the exact keeper PID
    // and pending projection lock identify the writer separately.
    let database_url = support::database_url();
    let separator = if database_url.contains('?') { '&' } else { '?' };
    let tagged_url = format!("{database_url}{separator}application_name={import_name}");
    let mut child = RunningJob(
        support::bin()
            .env("DATABASE_URL", tagged_url)
            .arg("run")
            .args(["--import-name", &import_name])
            .args(["--chunk-size", "100"])
            .args(["--reader", reader])
            .args([size_flag, "20"])
            .spawn()
            .expect("spawn tagged PostgreSQL workload"),
    );
    wait_for_guard_and_blocked_writer(&pool, &import_name, keeper_pid, &mut child.0).await;

    let customer_id = (dataset.id_offset + dataset.rows + 1) as i64;
    let blocked = attempt_conflicting_insert(&pool, customer_id).await;
    // Validate the only acceptable error while the keeper is still held.
    let failure = blocked.expect_err("concurrent source INSERT must not pass the source ShareLock");
    let sqlstate = match failure {
        sqlx::Error::Database(db) => db.code().map(|code| code.into_owned()),
        other => panic!("expected a PostgreSQL lock timeout, got {other:?}"),
    };
    assert_eq!(sqlstate.as_deref(), Some("55P03"));
    eprintln!("verified {reader}: concurrent source INSERT rejected with SQLSTATE 55P03");

    keeper
        .rollback()
        .await
        .expect("release the projection rendezvous");
    let status = child.0.wait().expect("wait for released background job");
    assert!(status.success(), "{reader} workload must complete normally");

    // Verify against the unchanged source before deliberately adding a row.
    let verified = support::verify(&import_name);
    assert!(
        verified.status.success(),
        "verify failed for {reader}: {}",
        String::from_utf8_lossy(&verified.stderr)
    );
    sqlx::query(
        "INSERT INTO app_source.source_customer (customer_id, full_name, is_active, balance_cents)          VALUES ($1, 'source-stability-probe-after', true, 0)",
    )
    .bind(customer_id)
    .execute(&pool)
    .await
    .expect("the same source INSERT must succeed after the workload releases its guard");
}

#[tokio::test]
async fn a_concurrent_write_is_blocked_while_a_run_holds_the_source_stability_guard() {
    source_write_waits_for_guard("cursor", "--fetch-size", 71).await;
}

#[tokio::test]
async fn a_concurrent_write_is_blocked_while_a_paging_run_holds_the_source_stability_guard() {
    source_write_waits_for_guard("paging", "--page-size", 72).await;
}
