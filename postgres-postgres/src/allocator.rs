//! Compile-time allocator selection for workload profiling.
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
        + cfg!(feature = "allocator-snmalloc") as u8)
        <= 1,
    "allocator features are mutually exclusive"
);

#[cfg(all(
    feature = "allocator-jemalloc",
    not(any(feature = "allocator-mimalloc", feature = "allocator-snmalloc"))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: tikv_jemallocator::Jemalloc = tikv_jemallocator::Jemalloc;

#[cfg(all(
    feature = "allocator-mimalloc",
    not(any(feature = "allocator-jemalloc", feature = "allocator-snmalloc"))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: mimalloc::MiMalloc = mimalloc::MiMalloc;

#[cfg(all(
    feature = "allocator-snmalloc",
    not(any(feature = "allocator-jemalloc", feature = "allocator-mimalloc"))
))]
#[global_allocator]
static GLOBAL_ALLOCATOR: snmalloc_rs::SnMalloc = snmalloc_rs::SnMalloc;

/// Stable identity recorded by allocator-specific smoke and later evidence.
/// The compile-time assertion above guarantees at most one selected feature.
/// Keep a single definition so invalid pairs fail at that assertion rather
/// than at name resolution before const evaluation can report the diagnostic.
pub const fn selected_allocator() -> &'static str {
    if cfg!(feature = "allocator-jemalloc") {
        "jemalloc"
    } else if cfg!(feature = "allocator-mimalloc") {
        "mimalloc"
    } else if cfg!(feature = "allocator-snmalloc") {
        "snmalloc"
    } else {
        "system"
    }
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

        #[cfg(not(any(
            feature = "allocator-jemalloc",
            feature = "allocator-mimalloc",
            feature = "allocator-snmalloc"
        )))]
        assert_eq!(selected_allocator(), "system");
    }
}
