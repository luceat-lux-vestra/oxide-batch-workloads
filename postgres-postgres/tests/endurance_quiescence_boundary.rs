#![cfg(any(target_os = "linux", target_os = "android"))]

mod support;

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::{Context, Result};
use futures_util::future::BoxFuture;
use postgres_postgres::endurance::sampling::{
    execute_sampled_recorded_iteration_with_options, FilesystemObservation, LinuxResourceProbe,
    ProcessObservation, ResourceProbe, SampledIterationOptions,
};
use postgres_postgres::endurance::CANONICAL_SEED;
use serde_json::Value;
use support::SeedOptions;
use tokio::sync::{oneshot, Notify};
use tokio::time::{sleep, timeout, Instant};

const SAMPLE_INTERVAL: Duration = Duration::from_millis(10);
const QUIESCENCE: Duration = Duration::from_millis(45);
const TEST_TIMEOUT: Duration = Duration::from_secs(30);

fn workload_binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_postgres-postgres"))
}

fn temp_root(label: &str) -> PathBuf {
    std::env::temp_dir().join(format!(
        "postgres-postgres-quiescence-{label}-{}",
        support::nonce()
    ))
}

fn read_samples(path: &Path) -> Vec<Value> {
    let text = fs::read_to_string(path).expect("read samples.jsonl");
    text.lines()
        .map(|line| serde_json::from_str(line).expect("parse resource sample JSON"))
        .collect()
}

struct DelayedQuiescenceStartProbe {
    inner: LinuxResourceProbe,
    entered: Arc<Notify>,
    release: Mutex<Option<oneshot::Receiver<()>>>,
}

impl ResourceProbe for DelayedQuiescenceStartProbe {
    fn process(&self, pid: u32, role: &str) -> Result<ProcessObservation> {
        self.inner.process(pid, role)
    }

    fn filesystem(&self, path: &Path) -> Result<FilesystemObservation> {
        self.inner.filesystem(path)
    }

    fn before_sample(&self, kind: &'static str) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move {
            if kind == "quiescence-start" {
                let release = self
                    .release
                    .lock()
                    .expect("lock delayed collection receiver")
                    .take()
                    .expect("quiescence-start collected once");
                self.entered.notify_one();
                timeout(TEST_TIMEOUT, release)
                    .await
                    .context("wait for collection release")?
                    .context("collection controller dropped")?;
            }
            Ok(())
        })
    }
}

struct FailingQuiescenceStartProbe {
    inner: LinuxResourceProbe,
}

impl ResourceProbe for FailingQuiescenceStartProbe {
    fn process(&self, pid: u32, role: &str) -> Result<ProcessObservation> {
        self.inner.process(pid, role)
    }

    fn filesystem(&self, path: &Path) -> Result<FilesystemObservation> {
        self.inner.filesystem(path)
    }

    fn before_sample(&self, kind: &'static str) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move {
            if kind == "quiescence-start" {
                anyhow::bail!("injected quiescence-start collection failure");
            }
            Ok(())
        })
    }
}

#[tokio::test]
async fn quiescence_clock_starts_after_persisted_start_sample() {
    support::migrate();
    support::reset();
    support::seed(SeedOptions {
        rows: 500,
        seed: CANONICAL_SEED,
    });

    let root = temp_root("delayed-start");
    let campaign_id = format!("quiescenceack{}", support::nonce());
    let database_url = support::database_url();
    let entered = Arc::new(Notify::new());
    let (release_tx, release_rx) = oneshot::channel();
    let probe = Arc::new(DelayedQuiescenceStartProbe {
        inner: LinuxResourceProbe,
        entered: entered.clone(),
        release: Mutex::new(Some(release_rx)),
    });

    let binary = workload_binary();
    let iteration = execute_sampled_recorded_iteration_with_options(
        &binary,
        &database_url,
        &root,
        &campaign_id,
        1,
        SampledIterationOptions {
            sample_interval: SAMPLE_INTERVAL,
            post_terminal_quiescence: QUIESCENCE,
            probe,
        },
    );
    tokio::pin!(iteration);

    tokio::select! {
        result = &mut iteration => panic!("iteration finished before blocked collection: {result:?}"),
        reached = timeout(TEST_TIMEOUT, entered.notified()) => {
            reached.expect("sampler must reach delayed quiescence-start collection");
        }
    }

    tokio::select! {
        result = &mut iteration => panic!("iteration finished with collection blocked: {result:?}"),
        () = sleep(QUIESCENCE + SAMPLE_INTERVAL) => {}
    }
    let before_release = read_samples(&root.join(&campaign_id).join("samples.jsonl"));
    assert!(!before_release
        .iter()
        .any(|sample| sample["sample_kind"] == "quiescence-start"));

    let released_at = Instant::now();
    release_tx.send(()).expect("release delayed collection");
    let result = timeout(TEST_TIMEOUT, &mut iteration)
        .await
        .expect("sampled iteration must finish after releasing collection")
        .expect("execute sampled iteration");
    assert!(
        released_at.elapsed() >= QUIESCENCE,
        "quiescence clock must begin only after the delayed start sample is collected"
    );

    let samples = read_samples(Path::new(&result.samples_path));
    let start = samples
        .iter()
        .position(|sample| sample["sample_kind"] == "quiescence-start")
        .expect("persisted quiescence-start");
    let end = samples
        .iter()
        .position(|sample| sample["sample_kind"] == "quiescence-end")
        .expect("persisted quiescence-end");
    let periodic = samples
        .iter()
        .enumerate()
        .filter(|(_, sample)| sample["sample_kind"] == "quiescence-periodic")
        .map(|(index, _)| index)
        .collect::<Vec<_>>();
    assert!(
        periodic.len() >= 2,
        "45 ms quiescence at 10 ms interval must retain multiple real periodic samples"
    );
    assert!(periodic.iter().all(|index| *index > start && *index < end));
    let start_timestamp = samples[start]["timestamp_unix_nanos_utc"]
        .as_u64()
        .expect("start sample timestamp");
    let end_timestamp = samples[end]["timestamp_unix_nanos_utc"]
        .as_u64()
        .expect("end sample timestamp");
    assert!(
        u128::from(end_timestamp.saturating_sub(start_timestamp)) >= QUIESCENCE.as_nanos(),
        "persisted start/end samples must span the requested quiescence duration"
    );

    fs::remove_dir_all(&root).expect("remove delayed quiescence evidence");
}

#[tokio::test]
async fn quiescence_collection_failure_releases_waiter_and_preserves_root_cause() {
    support::migrate();
    support::reset();
    support::seed(SeedOptions {
        rows: 137,
        seed: CANONICAL_SEED,
    });

    let root = temp_root("failed-start");
    let campaign_id = format!("quiescencefail{}", support::nonce());
    let database_url = support::database_url();
    let probe = Arc::new(FailingQuiescenceStartProbe {
        inner: LinuxResourceProbe,
    });

    let error = timeout(
        TEST_TIMEOUT,
        execute_sampled_recorded_iteration_with_options(
            &workload_binary(),
            &database_url,
            &root,
            &campaign_id,
            1,
            SampledIterationOptions {
                sample_interval: SAMPLE_INTERVAL,
                post_terminal_quiescence: QUIESCENCE,
                probe,
            },
        ),
    )
    .await
    .expect("sampler failure must release the quiescence waiter instead of deadlocking")
    .expect_err("injected quiescence-start collection failure must fail the iteration");
    let error_text = format!("{error:#}");
    assert!(
        error_text.contains("injected quiescence-start collection failure"),
        "returned error must preserve the sampler root cause: {error_text}"
    );

    let failures = fs::read_dir(root.join(&campaign_id).join("failures"))
        .expect("read failure evidence")
        .map(|entry| entry.expect("read failure entry").path())
        .collect::<Vec<_>>();
    assert_eq!(failures.len(), 1);
    let failure: Value =
        serde_json::from_reader(fs::File::open(&failures[0]).expect("open failure evidence"))
            .expect("parse failure evidence");
    assert!(
        failure["error"]
            .as_str()
            .is_some_and(|message| message.contains("injected quiescence-start collection failure")),
        "persisted failure must preserve the sampler root cause: {failure}"
    );

    fs::remove_dir_all(root).expect("remove failed quiescence evidence");
}
