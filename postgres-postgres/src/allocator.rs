//! Compile-time allocator selection for profiling campaign #266.
//!
//! The default build deliberately keeps Rust's platform system allocator.
//! Alternative allocators are opt-in Cargo features so normal workload
//! semantics and ordinary CI remain unchanged.

// Cargo features are additive, but these allocator implementations are not.
// Const evaluation rejects every invalid combination in a real Rust build,
// without treating intentionally unreachable compile_error! macros as
// extractor failures when a static analyzer explores multiple feature sets.
const _: () = assert!(
    (cfg!(feature = "allocator-jemalloc") as u8
        + cfg!(feature = "allocator-mimalloc") as u8
        + cfg!(feature = "allocator-snmalloc") as u8
        + cfg!(feature = "allocator-tcmalloc") as u8)
        <= 1,
    "allocator features are mutually exclusive"
);

#[cfg(all(
    feature = "allocator-jemalloc",
    not(any(
        feature = "allocator-mimalloc",
        feature = "allocator-snmalloc",
        feature = "allocator-tcmalloc"
    ))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: tikv_jemallocator::Jemalloc = tikv_jemallocator::Jemalloc;

#[cfg(all(
    feature = "allocator-mimalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-snmalloc",
        feature = "allocator-tcmalloc"
    ))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: mimalloc::MiMalloc = mimalloc::MiMalloc;

#[cfg(all(
    feature = "allocator-snmalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-mimalloc",
        feature = "allocator-tcmalloc"
    ))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: snmalloc_rs::SnMalloc = snmalloc_rs::SnMalloc;

#[cfg(all(
    feature = "allocator-tcmalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-mimalloc",
        feature = "allocator-snmalloc"
    ))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: tcmalloc_better::TCMalloc = tcmalloc_better::TCMalloc;

/// Start allocator-owned background housekeeping when the selected wrapper
/// requires it. Holding the returned handle for process lifetime keeps the
/// lifecycle explicit without changing non-TCMalloc builds.
#[cfg(feature = "allocator-tcmalloc")]
pub fn initialize_selected_allocator() -> Option<std::thread::JoinHandle<()>> {
    tcmalloc_better::TCMalloc::process_background_actions_thread()
}

/// Non-TCMalloc builds have no allocator-specific startup lifecycle.
#[cfg(not(feature = "allocator-tcmalloc"))]
pub fn initialize_selected_allocator() -> Option<std::thread::JoinHandle<()>> {
    None
}

/// Stable identity recorded by allocator-specific smoke and later evidence.
#[cfg(all(
    feature = "allocator-jemalloc",
    not(any(
        feature = "allocator-mimalloc",
        feature = "allocator-snmalloc",
        feature = "allocator-tcmalloc"
    ))
))]
pub const fn selected_allocator() -> &'static str {
    "jemalloc"
}

/// Stable identity recorded by allocator-specific smoke and later evidence.
#[cfg(all(
    feature = "allocator-mimalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-snmalloc",
        feature = "allocator-tcmalloc"
    ))
))]
pub const fn selected_allocator() -> &'static str {
    "mimalloc"
}

/// Stable identity recorded by allocator-specific smoke and later evidence.
#[cfg(all(
    feature = "allocator-snmalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-mimalloc",
        feature = "allocator-tcmalloc"
    ))
))]
pub const fn selected_allocator() -> &'static str {
    "snmalloc"
}

/// Stable identity recorded by allocator-specific smoke and later evidence.
#[cfg(all(
    feature = "allocator-tcmalloc",
    not(any(
        feature = "allocator-jemalloc",
        feature = "allocator-mimalloc",
        feature = "allocator-snmalloc"
    ))
))]
pub const fn selected_allocator() -> &'static str {
    "tcmalloc"
}

/// Stable identity recorded by allocator-specific smoke and later evidence.
#[cfg(not(any(
    feature = "allocator-jemalloc",
    feature = "allocator-mimalloc",
    feature = "allocator-snmalloc",
    feature = "allocator-tcmalloc"
)))]
pub const fn selected_allocator() -> &'static str {
    "system"
}

#[cfg(test)]
mod tests {
    use super::selected_allocator;

    #[test]
    fn selected_allocator_matches_build_feature() {
        #[cfg(feature = "allocator-jemalloc")]
        assert_eq!(selected_allocator(), "jemalloc");

        #[cfg(feature = "allocator-mimalloc")]
        assert_eq!(selected_allocator(), "mimalloc");

        #[cfg(feature = "allocator-snmalloc")]
        assert_eq!(selected_allocator(), "snmalloc");

        #[cfg(feature = "allocator-tcmalloc")]
        assert_eq!(selected_allocator(), "tcmalloc");

        #[cfg(not(any(
            feature = "allocator-jemalloc",
            feature = "allocator-mimalloc",
            feature = "allocator-snmalloc",
            feature = "allocator-tcmalloc"
        )))]
        assert_eq!(selected_allocator(), "system");
    }
}
