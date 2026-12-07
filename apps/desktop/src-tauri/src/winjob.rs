//! Windows Job Object safety net (ADR-004).
//!
//! The app process joins a job with KILL_ON_JOB_CLOSE. Every child (engine launcher, the real
//! interpreter it spawns, WebView2) inherits the job, so if the app dies for any reason the OS
//! closes the job handle and terminates them. BREAKAWAY_OK lets a future feature that must
//! outlive the app (e.g. opening a file in another program) opt out explicitly.

use win32job::{ExtendedLimitInfo, Job};

pub fn kill_children_with_app() {
    let mut info = ExtendedLimitInfo::new();
    info.limit_kill_on_job_close().limit_breakaway_ok();
    let result = Job::create_with_limit_info(&info).and_then(|job| {
        job.assign_current_process()?;
        Ok(job)
    });
    match result {
        // The handle must stay open for the whole process lifetime; the OS closes it on exit.
        Ok(job) => {
            let _ = job.into_handle();
        }
        Err(err) => eprintln!("job object unavailable, relying on stdin/parent watchdogs: {err}"),
    }
}
