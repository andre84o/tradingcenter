use tauri::Manager;
#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  tauri::Builder::default()
    .setup(|app| {
      if cfg!(debug_assertions) {
        app.handle().plugin(
          tauri_plugin_log::Builder::default()
            .level(log::LevelFilter::Info)
            .build(),
        )?;

        // Dev: open window pointing to Next.js dev server
        tauri::WebviewWindowBuilder::new(
          app,
          "main",
          tauri::WebviewUrl::External("http://localhost:3000".parse().unwrap()),
        )
        .title("TradingCenter")
        .inner_size(1440.0, 900.0)
        .min_inner_size(1024.0, 600.0)
        .build()?;
      } else {
        // Production: start bundled Next.js server then open window
        let resource_dir = app.path().resource_dir()
          .expect("Could not find resource directory");
        let server_dir = resource_dir.join("server");
        let server_js = server_dir.join("server.js");

        if server_js.exists() {
          let _ = std::process::Command::new("cmd")
            .args(["/c", "node", server_js.to_str().unwrap()])
            .current_dir(&server_dir)
            .env("PORT", "3000")
            .env("HOSTNAME", "127.0.0.1")
            .creation_flags(0x08000000) // CREATE_NO_WINDOW — no console popup
            .spawn();

          // Wait for Next.js to be ready
          let mut ready = false;
          for _ in 0..20 {
            std::thread::sleep(std::time::Duration::from_millis(500));
            if std::net::TcpStream::connect("127.0.0.1:3000").is_ok() {
              ready = true;
              break;
            }
          }
          if !ready {
            return Err("Next.js server did not start in time".into());
          }
        }

        tauri::WebviewWindowBuilder::new(
          app,
          "main",
          tauri::WebviewUrl::External("http://localhost:3000".parse().unwrap()),
        )
        .title("TradingCenter")
        .inner_size(1440.0, 900.0)
        .min_inner_size(1024.0, 600.0)
        .build()?;
      }

      Ok(())
    })
    .run(tauri::generate_context!())
    .expect("error while building tauri application");
}
