fn main() {
    // Re-run only if icon or UI assets change
    println!("cargo:rerun-if-changed=vector.ico");
    println!("cargo:rerun-if-changed=ui/dock.html");
    println!("cargo:rerun-if-changed=ui/popup.html");
    println!("cargo:rerun-if-changed=ui/start_page.html");
}
