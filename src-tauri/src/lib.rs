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

  // Build "Research" menu
  let walk_forward = MenuItem::with_id(app, "research:walk-forward", "Walk-forward Runs", true, None::<&str>)?;
  let experiments  = MenuItem::with_id(app, "research:experiments",  "Strategy Experiments", true, None::<&str>)?;
  let challengers  = MenuItem::with_id(app, "research:challengers",  "Challenger History", true, None::<&str>)?;
  let analysis     = MenuItem::with_id(app, "research:analysis",     "Learning Analysis", true, None::<&str>)?;
  let learning     = MenuItem::with_id(app, "research:learning",     "Learning Sources", true, None::<&str>)?;

  let capabilities = MenuItem::with_id(app, "research:capabilities", "System Needs", true, None::<&str>)?;

  let research = Submenu::with_items(app, "Research", true, &[
    &walk_forward,
    &experiments,
    &challengers,
    &analysis,
    &learning,
    &capabilities,
  ])?;

  // Build "Analys" menu
  let accuracy  = MenuItem::with_id(app, "panel:accuracy",  "Accuracy",  true, None::<&str>)?;
  let quant     = MenuItem::with_id(app, "panel:quant",     "Quant",     true, None::<&str>)?;
  let decisions = MenuItem::with_id(app, "panel:decisions", "Decisions", true, None::<&str>)?;

  let analys = Submenu::with_items(app, "Analys", true, &[
    &accuracy,
    &quant,
    &decisions,
  ])?;

  // Overview — direct menu bar item (no submenu)
  let overview = MenuItem::with_id(app, "view:overview", "Dashboard", true, None::<&str>)?;

  // Build "Monitoring" menu
  let mon_agents = MenuItem::with_id(app, "monitoring:agents", "Agents",        true, None::<&str>)?;
  let mon_chart  = MenuItem::with_id(app, "monitoring:chart",  "Trading Chart", true, None::<&str>)?;

  let monitoring = Submenu::with_items(app, "Monitoring", true, &[
    &mon_agents,
    &mon_chart,
  ])?;

  // Build "Language" menu
  let lang_sv = MenuItem::with_id(app, "lang:sv", "Svenska", true, None::<&str>)?;
  let lang_en = MenuItem::with_id(app, "lang:en", "English", true, None::<&str>)?;

  let language = Submenu::with_items(app, "Language", true, &[
    &lang_sv,
    &lang_en,
  ])?;

  let menu = Menu::with_items(app, &[&fil, &overview, &research, &analys, &monitoring, &language])?;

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
      "research:walk-forward" => { let _ = win.emit("menu-navigate", "research:walk-forward"); }
      "research:experiments"  => { let _ = win.emit("menu-navigate", "research:experiments"); }
      "research:challengers"  => { let _ = win.emit("menu-navigate", "research:challengers"); }
      "research:analysis"     => { let _ = win.emit("menu-navigate", "research:analysis"); }
      "research:learning"     => { let _ = win.emit("menu-navigate", "research:learning"); }
      "research:capabilities" => { let _ = win.emit("menu-navigate", "research:capabilities"); }
      "panel:accuracy"        => { let _ = win.emit("menu-panel", "accuracy"); }
      "panel:quant"           => { let _ = win.emit("menu-panel", "quant"); }
      "panel:decisions"       => { let _ = win.emit("menu-panel", "decisions"); }
      "view:overview"     => { let _ = win.emit("menu-view", "overview"); }
      "monitoring:agents" => { let _ = win.emit("menu-view", "agents"); }
      "monitoring:chart"  => { let _ = win.emit("menu-view", "chart"); }
      "lang:sv"               => { let _ = win.emit("menu-language", "sv"); }
      "lang:en"               => { let _ = win.emit("menu-language", "en"); }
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
