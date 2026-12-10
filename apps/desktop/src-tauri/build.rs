fn main() {
    // Declaring the app commands makes them permission-gated: only the commands granted in
    // capabilities/*.json are callable from the WebView.
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["engine_status", "engine_request", "engine_restart", "save_text_file", "save_export_files"]),
        ),
    )
    .expect("failed to run tauri-build");
}
