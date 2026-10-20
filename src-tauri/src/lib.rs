use tauri::{
  menu::{Menu, MenuItem, PredefinedMenuItem, Submenu},
  Emitter, Manager,
};
#[cfg(windows)]
use std::os::windows::process::CommandExt;

fn build_window(app: &tauri::App, url: &str) -> tauri::Result<tauri::WebviewWindow> {
  // Build "Fil" menu
  let minimize = MenuItem::with_id(app, "minimize", "Minimera", true, None::<&str>)?;
  let fullscreen = MenuItem::with_id(app, "fullscreen", "Fullskärm", true, None::<&str>)?;
  let separator = PredefinedMenuItem::separator(app)?;
  let logout = MenuItem::with_id(app, "logout", "Logga ut", true, None::<&str>)?;
  let close = PredefinedMenuItem::close_window(app, Some("Stäng"))?;

  let fil = Submenu::with_items(app, "    Fil", true, &[
    &minimize,
    &fullscreen,
    &separator,
    &logout,
    &close,
  ])?;

  // Only "Fil" remains: navigation lives in the dashboard itself and the
  // language switch is in the dashboard header.
  let menu = Menu::with_items(app, &[&fil])?;

  let window = tauri::WebviewWindowBuilder::new(
    app,
    "main",
    tauri::WebviewUrl::External(url.parse().unwrap()),
  )
  .title("TradingCenter")
  .inner_size(1440.0, 900.0)
  .min_inner_size(1024.0, 600.0)
  .menu(menu)
  .build()?;

  // Handle menu events
  let win = window.clone();
  window.on_menu_event(move |_window, event| {
    match event.id().as_ref() {
      "minimize"   => { let _ = win.minimize(); }
      "fullscreen" => { let _ = win.set_fullscreen(!win.is_fullscreen().unwrap_or(false)); }
      "logout"     => { let _ = win.emit("menu-logout", ()); }
      _ => {}
    }
  });

  Ok(window)
}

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
        build_window(app, "http://localhost:3000")?;
      } else {
        // Production: start bundled Next.js server then open window
        let resource_dir = app.path().resource_dir()
          .expect("Could not find resource directory");
        let server_dir = resource_dir.join("server");
        let server_js = server_dir.join("server.js");

        if server_js.exists() {
          // Resolve node.exe — installed apps may not have npm PATH
          let node_exe = ["node.exe",
            "C:\\Program Files\\nodejs\\node.exe",
            "C:\\Program Files (x86)\\nodejs\\node.exe",
          ].iter()
            .find(|p| std::path::Path::new(*p).exists() || *p == &"node.exe")
            .copied()
            .unwrap_or("node.exe");

          let _ = std::process::Command::new(node_exe)
            .arg(server_js.to_str().unwrap())
            .current_dir(&server_dir)
            .env("PORT", "3000")
            .env("HOSTNAME", "127.0.0.1")
            .creation_flags(0x08000000)
            .spawn();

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

        build_window(app, "http://localhost:3000")?;
      }

      Ok(())
    })
    .run(tauri::generate_context!())
    .expect("error while building tauri application");
}
