#![cfg(any(target_os = "linux", target_os = "android"))]

mod support;

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use anyhow::Result;
use postgres_postgres::endurance::sampling::{
    execute_sampled_recorded_iteration_with_quiescence_and_probe, FilesystemObservation,
    LinuxResourceProbe, ProcessObservation, ResourceProbe,
};
use postgres_postgres::endurance::CANONICAL_SEED;
use serde_json::Value;
use support::SeedOptions;
use tokio::time::{sleep, timeout, Instant};

const SAMPLE_INTERVAL: Duration = Duration::from_millis(10);
const QUIESCENCE: Duration = Duration::from_millis(45);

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
    entered: Arc<AtomicBool>,
    release: Arc<AtomicBool>,
}

impl ResourceProbe for DelayedQuiescenceStartProbe {
    fn process(&self, pid: u32, role: &str) -> Result<ProcessObservation> {
        self.inner.process(pid, role)
    }

    fn filesystem(&self, path: &Path) -> Result<FilesystemObservation> {
        self.inner.filesystem(path)
    }

    fn before_sample(&self, kind: &'static str) -> Result<()> {
        if kind == "quiescence-start" {
            self.entered.store(true, Ordering::SeqCst);
            while !self.release.load(Ordering::SeqCst) {
                std::thread::sleep(Duration::from_millis(1));
            }
        }
        Ok(())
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

    fn before_sample(&self, kind: &'static str) -> Result<()> {
        if kind == "quiescence-start" {
            anyhow::bail!("injected quiescence-start collection failure");
        }
        Ok(())
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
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
    let entered = Arc::new(AtomicBool::new(false));
    let release = Arc::new(AtomicBool::new(false));
    let probe = Arc::new(DelayedQuiescenceStartProbe {
        inner: LinuxResourceProbe,
        entered: entered.clone(),
        release: release.clone(),
    });

    let task_root = root.clone();
    let task_campaign = campaign_id.clone();
    let task_database = database_url.clone();
    let task = tokio::spawn(async move {
        execute_sampled_recorded_iteration_with_quiescence_and_probe(
            &workload_binary(),
            &task_database,
            &task_root,
            &task_campaign,
            1,
            SAMPLE_INTERVAL,
            QUIESCENCE,
            probe,
        )
        .await
    });

    timeout(Duration::from_secs(5), async {
        while !entered.load(Ordering::SeqCst) {
            sleep(Duration::from_millis(1)).await;
        }
    })
    .await
    .expect("sampler must reach delayed quiescence-start collection");

    sleep(QUIESCENCE + Duration::from_millis(20)).await;
    assert!(
        !task.is_finished(),
        "nominal quiescence must not elapse while quiescence-start collection is blocked"
    );

    let released_at = Instant::now();
    release.store(true, Ordering::SeqCst);
    let result = timeout(Duration::from_secs(10), task)
        .await
        .expect("sampled iteration must finish after releasing collection")
        .expect("join sampled iteration")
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

    fs::remove_dir_all(root).expect("remove delayed quiescence evidence");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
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
        Duration::from_secs(10),
        execute_sampled_recorded_iteration_with_quiescence_and_probe(
            &workload_binary(),
            &database_url,
            &root,
            &campaign_id,
            1,
            SAMPLE_INTERVAL,
            QUIESCENCE,
            probe,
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
