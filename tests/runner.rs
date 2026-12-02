mod common;

use common::TestSandbox;
use std::time::{Duration, Instant};
use tokenscope::adapters::refresh::{RefreshOutcome, gate};
use tokenscope::adapters::runner::{FailureKind, Spec};
use tokenscope::adapters::{agy, claude_usage, codex_usage};

fn locked<R>(f: impl FnOnce() -> R) -> R {
    TestSandbox::with_spawn_lock(f)
}

const T: Duration = Duration::from_secs(5);

#[test]
fn run_ok_captures_stdout() {
    let sb = TestSandbox::new();
    let bin = sb.fake_ok("tool", "hello");
    let out = locked(|| Spec::new("tool", &bin, T).run(b"")).unwrap();
    assert_eq!(out.text(), "hello");
    assert!(out.status.success());
}

#[test]
fn run_fail_is_data_with_exit_status() {
    let sb = TestSandbox::new();
    let bin = sb.fake_fail("tool", 3, "boom");
    let out = locked(|| Spec::new("tool", &bin, T).run(b"")).unwrap();
    assert_eq!(out.status.code(), Some(3));
    assert!(out.stdout.is_empty());
}

#[test]
fn run_hang_times_out_quickly() {
    let sb = TestSandbox::new();
    let bin = sb.fake_hang("tool", 30);
    let t = Instant::now();
    let e = locked(|| Spec::new("tool", &bin, Duration::from_millis(300)).run(b"")).unwrap_err();
    assert_eq!(e.kind, FailureKind::Timeout);
    assert!(e.to_string().contains("timed out"), "{e}");
    assert!(t.elapsed() < Duration::from_secs(5));
}

#[test]
fn missing_binary_is_not_installed() {
    let sb = TestSandbox::new();
    let e = Spec::new("tool", &sb.bin_dir.join("nope"), T)
        .run(b"")
        .unwrap_err();
    assert_eq!(e.kind, FailureKind::NotInstalled);
}

#[test]
fn args_are_passed_verbatim_and_dir_is_created() {
    let sb = TestSandbox::new();
    let bin = sb.write_fake_bin("tool", "printf '%s|' \"$@\"; pwd\n");
    let dir = sb.home.join("iso/nested");
    let out = locked(|| {
        Spec::new("tool", &bin, T)
            .args(["a b", "$(touch pwned)", ";x"])
            .dir(&dir)
            .run(b"")
    })
    .unwrap();
    let text = out.text();
    assert!(text.starts_with("a b|$(touch pwned)|;x|"), "{text}");
    assert!(text.trim_end().ends_with("iso/nested"), "{text}");
    assert!(!dir.join("pwned").exists());
}

#[test]
fn gate_classifies_not_installed_and_throttled() {
    let sb = TestSandbox::new();
    let missing = gate(&sb.conn, &sb.bin_dir.join("nope"), "k", sb.now).unwrap();
    assert_eq!(missing, Err(RefreshOutcome::NotInstalled));
    assert_eq!(
        RefreshOutcome::NotInstalled.failure_kind(),
        Some(FailureKind::NotInstalled)
    );
    let bin = sb.fake_ok("tool", "x");
    assert!(gate(&sb.conn, &bin, "k", sb.now).unwrap().is_ok());
    let again = gate(&sb.conn, &bin, "k", sb.now + 1).unwrap().unwrap_err();
    assert_eq!(again.failure_kind(), Some(FailureKind::Throttled));
    assert_eq!(RefreshOutcome::Ran.failure_kind(), None);
}

#[test]
fn converse_answers_errors_and_hangs() {
    let sb = TestSandbox::new();
    let msgs = ["{}".to_string()];
    let ok = sb.fake_ok("c1", "noise\n{\"id\":7}\n");
    let v = locked(|| {
        Spec::new("c1", &ok, T).converse(&msgs, |l| {
            let v: serde_json::Value = serde_json::from_str(l).ok()?;
            Some(Ok(v["id"].as_i64()))
        })
    })
    .unwrap();
    assert_eq!(v, Some(7));

    let silent = sb.fake_ok("c2", "");
    let e = locked(|| Spec::new("c2", &silent, T).converse(&msgs, |_| Some(Ok(())))).unwrap_err();
    assert_eq!(e.kind, FailureKind::Exit);

    let hang = sb.fake_hang("c3", 30);
    let e = locked(|| {
        Spec::new("c3", &hang, Duration::from_millis(300)).converse(&msgs, |_| Some(Ok(())))
    })
    .unwrap_err();
    assert_eq!(e.kind, FailureKind::Timeout);
}

fn kind_of(e: anyhow::Error) -> FailureKind {
    e.downcast_ref::<tokenscope::adapters::runner::RunError>()
        .expect("RunError")
        .kind
}

#[test]
fn adapters_classify_hang_fail_and_malformed_without_real_clis() {
    let mut sb = TestSandbox::new();
    let (paths, cfg, now) = (sb.paths.clone(), sb.cfg.clone(), sb.now);

    let hang = sb.fake_hang("agy", 30);
    let e = locked(|| {
        agy::refresh_with_timeout(
            &paths,
            &cfg,
            &mut sb.conn,
            &hang,
            now,
            Duration::from_millis(300),
        )
    })
    .unwrap_err();
    assert_eq!(kind_of(e), FailureKind::Timeout);

    let fail = sb.fake_fail("claude", 1, "bad");
    let e =
        locked(|| claude_usage::refresh_with(&paths, &cfg, &mut sb.conn, &fail, now)).unwrap_err();
    assert_eq!(kind_of(e), FailureKind::Exit);

    let junk = sb.fake_malformed("claude2", "not usage at all");
    let e = locked(|| claude_usage::refresh_with(&paths, &cfg, &mut sb.conn, &junk, now + 1000))
        .unwrap_err();
    assert_eq!(kind_of(e), FailureKind::Parse);

    let junk = sb.fake_malformed("codex", "garbage\n");
    let e =
        codex_usage::refresh_with_timeout(&paths, &cfg, &mut sb.conn, &junk, now, T).unwrap_err();
    assert_eq!(kind_of(e), FailureKind::Exit);
}
