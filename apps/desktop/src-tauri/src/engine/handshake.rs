//! Parses the engine's stdout events (docs/API_CONTRACTS.md, "Handshake").

use serde::Deserialize;

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(tag = "event", rename_all = "lowercase")]
pub enum EngineEvent {
    Ready { port: u16, pid: u32, version: String, api: String },
    Fatal { message: String },
}

/// Returns `None` for lines that are not engine events (they are ignored).
pub fn parse_event(line: &str) -> Option<EngineEvent> {
    serde_json::from_str(line.trim()).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_ready() {
        let event = parse_event(r#"{"event":"ready","port":53122,"pid":42,"version":"0.1.0","api":"v1"}"#);
        assert_eq!(
            event,
            Some(EngineEvent::Ready { port: 53122, pid: 42, version: "0.1.0".into(), api: "v1".into() })
        );
    }

    #[test]
    fn parses_fatal_with_crlf() {
        let event = parse_event("{\"event\":\"fatal\",\"message\":\"invalid configuration\"}\r\n");
        assert_eq!(event, Some(EngineEvent::Fatal { message: "invalid configuration".into() }));
    }

    #[test]
    fn ignores_noise_and_invalid_ports() {
        assert_eq!(parse_event("INFO something"), None);
        assert_eq!(parse_event(r#"{"event":"other"}"#), None);
        assert_eq!(parse_event(r#"{"event":"ready","port":70000,"pid":1,"version":"x","api":"v1"}"#), None);
    }
}
