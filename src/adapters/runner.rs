//! The one place that runs external provider CLIs (`claude`, `codex`, `agy`) on demand:
//! argv only (never a shell string), an isolated working directory, a hard timeout that
//! kills the whole process group, and failures classified as a [`FailureKind`].

use std::ffi::OsString;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::{Duration, Instant};

/// Why a provider run did not produce a reading.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FailureKind {
    NotInstalled,
    Throttled,
    Timeout,
    /// The process could not be started, or exited without answering.
    Exit,
    /// It answered, but not with anything we understand (or reported an error itself).
    Parse,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RunError {
    pub kind: FailureKind,
    pub message: String,
}

impl RunError {
    pub fn new(kind: FailureKind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: message.into(),
        }
    }
    pub fn parse(message: impl Into<String>) -> Self {
        Self::new(FailureKind::Parse, message)
    }
}

impl std::fmt::Display for RunError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for RunError {}

#[derive(Debug)]
pub struct RunOutput {
    pub stdout: Vec<u8>,
    pub status: ExitStatus,
}

impl RunOutput {
    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.stdout).into_owned()
    }
}

/// A provider invocation: `tool` is the human name used in messages (`"claude /usage"`).
pub struct Spec {
    tool: String,
    bin: PathBuf,
    args: Vec<OsString>,
    dir: Option<PathBuf>,
    timeout: Duration,
}

impl Spec {
    pub fn new(tool: &str, bin: &Path, timeout: Duration) -> Self {
        Self {
            tool: tool.to_string(),
            bin: bin.to_path_buf(),
            args: vec![],
            dir: None,
            timeout,
        }
    }

    pub fn args<I, S>(mut self, args: I) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<OsString>,
    {
        self.args.extend(args.into_iter().map(Into::into));
        self
    }

    /// Working directory for the run; created if missing. Callers pass a directory under
    /// `~/.tokenscope` so a tool never writes next to the user's projects.
    pub fn dir(mut self, dir: &Path) -> Self {
        self.dir = Some(dir.to_path_buf());
        self
    }

    fn command(&self) -> Result<Command, RunError> {
        let mut cmd = Command::new(&self.bin);
        cmd.args(&self.args);
        if let Some(dir) = &self.dir {
            std::fs::create_dir_all(dir).map_err(|e| {
                RunError::new(
                    FailureKind::Exit,
                    format!("{} could not use {}: {e}", self.tool, dir.display()),
                )
            })?;
            cmd.current_dir(dir);
        }
        Ok(cmd)
    }

    /// Run to completion with `input` on stdin; stdout is captured. A non-zero exit is
    /// returned as data (`status`) for the caller to weigh against what it could parse.
    pub fn run(&self, input: &[u8]) -> Result<RunOutput, RunError> {
        run_command(self.command()?, &self.tool, input, self.timeout)
    }

    /// Line-oriented conversation (JSON-RPC over stdio): write `messages`, keep stdin open
    /// (some servers stop at EOF without replying) and feed each stdout line to `on_line`
    /// until it returns `Some`. The process group is killed as soon as that happens.
    pub fn converse<T>(
        &self,
        messages: &[String],
        mut on_line: impl FnMut(&str) -> Option<Result<T, RunError>>,
    ) -> Result<T, RunError> {
        let mut child = spawn(self.command()?, &self.tool)?;
        let mut stdin = child.stdin.take().expect("piped stdin");
        let stdout = child.stdout.take().expect("piped stdout");
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let result = (|| {
            for m in messages {
                writeln!(stdin, "{m}").map_err(|e| {
                    RunError::new(
                        FailureKind::Exit,
                        format!("{} closed its input: {e}", self.tool),
                    )
                })?;
            }
            stdin.flush().ok();
            let deadline = Instant::now() + self.timeout;
            loop {
                match rx.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
                    Ok(line) => {
                        if let Some(r) = on_line(&line) {
                            return r;
                        }
                    }
                    Err(RecvTimeoutError::Timeout) => {
                        return Err(timed_out(&self.tool, self.timeout));
                    }
                    Err(RecvTimeoutError::Disconnected) => {
                        return Err(RunError::new(
                            FailureKind::Exit,
                            format!("{} exited without answering", self.tool),
                        ));
                    }
                }
            }
        })();
        drop(stdin);
        kill_group(&mut child);
        result
    }
}

fn spawn(mut cmd: Command, tool: &str) -> Result<Child, RunError> {
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .process_group(0);
    cmd.spawn().map_err(|e| {
        let kind = if e.kind() == std::io::ErrorKind::NotFound {
            FailureKind::NotInstalled
        } else {
            FailureKind::Exit
        };
        RunError::new(kind, format!("{tool} failed to start: {e}"))
    })
}

/// Run `cmd` in its own process group with `input` on stdin within `timeout`; stdout is
/// captured, a run that outlives the timeout is killed (group included).
pub fn run_command(
    cmd: Command,
    tool: &str,
    input: &[u8],
    timeout: Duration,
) -> Result<RunOutput, RunError> {
    let mut child = spawn(cmd, tool)?;
    let deadline = Instant::now() + timeout;
    if let Some(mut si) = child.stdin.take() {
        let data = input.to_vec();
        // separate thread: a child that never reads stdin must not block us
        std::thread::spawn(move || {
            let _ = si.write_all(&data);
        });
    }
    let (tx, rx) = mpsc::channel();
    if let Some(mut so) = child.stdout.take() {
        std::thread::spawn(move || {
            let mut buf = vec![];
            let _ = so.read_to_end(&mut buf);
            let _ = tx.send(buf);
        });
    }
    let out = rx.recv_timeout(deadline.saturating_duration_since(Instant::now()));
    // stdout closed (or timed out): give the process the rest of the budget to exit
    while Instant::now() < deadline {
        if let Ok(Some(status)) = child.try_wait() {
            return Ok(RunOutput {
                stdout: out.unwrap_or_default(),
                status,
            });
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    kill_group(&mut child);
    Err(timed_out(tool, timeout))
}

fn timed_out(tool: &str, timeout: Duration) -> RunError {
    RunError::new(
        FailureKind::Timeout,
        format!("{tool} timed out after {}s", timeout.as_secs_f32()),
    )
}

/// The child leads its own process group; kill the whole group so grandchildren die too.
pub fn kill_group(child: &mut Child) {
    let _ = Command::new("kill")
        .args(["-KILL", "--", &format!("-{}", child.id())])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    let _ = child.kill();
    let _ = child.wait();
}
