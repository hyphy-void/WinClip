fn main() {
    let version = env!("CARGO_PKG_VERSION");
    let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let qt = root.join("../../build/qt/6.10.2/msvc2022_64");
    assert!(
        qt.join("include/QtWidgets").is_dir(),
        "Install Qt 6.10.2 using native/rust/build.ps1"
    );
    println!("cargo:rerun-if-changed=qt.cpp");
    println!("cargo:rerun-if-changed=glass.h");
    println!("cargo:rerun-if-changed=tray_menu.h");
    cc::Build::new()
        .cpp(true)
        .include(qt.join("include"))
        .flags([
            "/std:c++17",
            "/utf-8",
            "/EHsc",
            "/Zc:__cplusplus",
            "/permissive-",
        ])
        .define("NOMINMAX", None)
        .define("QT_NO_DEBUG", None)
        .define("WINCLIP_VERSION", format!("\"{version}\"").as_str())
        .file("update.cpp")
        .file("qt.cpp")
        .compile("qt_widgets");
    println!(
        "cargo:rustc-link-search=native={}",
        qt.join("lib").display()
    );
    for lib in ["Qt6Widgets", "Qt6Gui", "Qt6Core"] {
        println!("cargo:rustc-link-lib=dylib={lib}");
    }
    println!("cargo:rerun-if-changed=update.cpp");
    println!("cargo:rustc-link-lib=winhttp");
    println!("cargo:rerun-if-env-changed=L2HC_RC");
    if let Ok(rc) = std::env::var("L2HC_RC") {
        println!("cargo:rerun-if-changed=tray.rc");
        println!("cargo:rerun-if-changed=../desktop/winclip.ico");
        let res = format!("{}/tray.res", std::env::var("OUT_DIR").unwrap());
        assert!(
            std::process::Command::new(rc)
                .args([
                    "/nologo",
                    "/d",
                    &format!("FILE_VERSION={},0", version.replace('.', ",")),
                    "/d",
                    &format!("VERSION_TEXT=\"{version}\""),
                    "/fo",
                    &res,
                    "tray.rc"
                ])
                .status()
                .unwrap()
                .success()
        );
        println!("cargo:rustc-link-arg-bin=l2hc={res}");
    }
    for p in [
        "../../src/l2hc_native.c",
        "../../src/l2hc_tables.h",
        "../../include/l2hc_native.h",
    ] {
        println!("cargo:rerun-if-changed={p}");
    }
    cc::Build::new()
        .define("L2HC_CUSTOM_MDCT", None)
        .include("../../include")
        .file("../../src/l2hc_native.c")
        .opt_level(2)
        .compile("codec");
}
