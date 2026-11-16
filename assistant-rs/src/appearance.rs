//! 見た目(ライト/ダーク)。
pub struct Variant { pub gtk: &'static str, pub icons: &'static str, pub wm: &'static str, pub mode: &'static str }
pub const LIGHT: Variant = Variant { gtk: "WhiteSur-Light-solid", icons: "WhiteSur", wm: "WhiteSur-Light-solid", mode: "light" };
pub const DARK: Variant = Variant { gtk: "WhiteSur-Dark-solid", icons: "WhiteSur-dark", wm: "WhiteSur-Dark-solid", mode: "dark" };
pub fn variant(dark: bool) -> &'static Variant { if dark { &DARK } else { &LIGHT } }
