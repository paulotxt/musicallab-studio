//! Validation of UI → engine requests (ADR-002). The WebView can only reach the local engine's
//! `/api/v1/` routes with a fixed set of methods; it can never choose the host or run commands.

use reqwest::Method;

pub const API_PREFIX: &str = "/api/v1/";
const MAX_PATH_LEN: usize = 2048;

pub fn validate_method(method: &str) -> Result<Method, String> {
    match method {
        "GET" => Ok(Method::GET),
        "POST" => Ok(Method::POST),
        "PUT" => Ok(Method::PUT),
        "PATCH" => Ok(Method::PATCH),
        "DELETE" => Ok(Method::DELETE),
        other => Err(format!("method not allowed: {other}")),
    }
}

pub fn validate_path(path: &str) -> Result<(), String> {
    if path.len() > MAX_PATH_LEN {
        return Err("path too long".into());
    }
    if !path.starts_with(API_PREFIX) {
        return Err(format!("path must start with {API_PREFIX}"));
    }
    if !path.chars().all(|c| c.is_ascii_graphic()) {
        return Err("path must be printable ASCII without spaces".into());
    }
    let route = path.split('?').next().unwrap_or(path);
    let forbidden = ["..", "\\", "//", "://", "#", "@"];
    if let Some(bad) = forbidden.iter().find(|f| route.contains(**f)) {
        return Err(format!("path contains forbidden sequence {bad:?}"));
    }
    if path.contains('#') {
        return Err("fragments are not allowed".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_api_routes() {
        assert!(validate_path("/api/v1/health").is_ok());
        assert!(validate_path("/api/v1/projects?q=rock%20n%20roll").is_ok());
        assert!(validate_path("/api/v1/jobs/3f2a/cancel").is_ok());
    }

    #[test]
    fn rejects_escapes_and_foreign_targets() {
        for bad in [
            "/api/v2/health",
            "/health",
            "http://example.com/api/v1/health",
            "/api/v1/../admin",
            "/api/v1/%2e%2e/x/..",
            "/api/v1//etc",
            "/api/v1\\x",
            "/api/v1/a b",
            "/api/v1/a\nb",
            "/api/v1/user@host",
            "/api/v1/health#frag",
            "",
        ] {
            assert!(validate_path(bad).is_err(), "should reject {bad:?}");
        }
        assert!(validate_path(&format!("/api/v1/{}", "a".repeat(3000))).is_err());
    }

    #[test]
    fn methods_are_allowlisted() {
        assert_eq!(validate_method("GET").unwrap(), Method::GET);
        assert!(validate_method("get").is_err());
        assert!(validate_method("TRACE").is_err());
        assert!(validate_method("CONNECT").is_err());
    }
}
