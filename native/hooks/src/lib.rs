//! Windfall's global input hooks, on their own native thread.
//!
//! Windows calls a low-level hook for every key press and mouse move on the
//! whole PC, and waits for it. In Python that meant taking the GIL on the GUI
//! thread for each event, so a busy interpreter made the user's own typing and
//! cursor lag (and Windows silently drops hooks that are too slow). Here the
//! hooks only touch atomics and return at once; Python reads counters.
//!
//! C ABI, loaded with ctypes. All state is process-global: one hook thread.

use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU32, AtomicU64, AtomicUsize, Ordering::SeqCst};
use std::sync::Mutex;

use windows_sys::Win32::Foundation::{HINSTANCE, HWND, LPARAM, LRESULT, WPARAM};
use windows_sys::Win32::System::LibraryLoader::{
    GetModuleHandleExW, GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
};
use windows_sys::Win32::System::SystemInformation::GetTickCount64;
use windows_sys::Win32::System::Threading::GetCurrentThreadId;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, DispatchMessageW, GetMessageW, PeekMessageW, PostMessageW, PostThreadMessageW,
    SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx, KBDLLHOOKSTRUCT, LLKHF_INJECTED, MSG,
    MSLLHOOKSTRUCT, PM_NOREMOVE, WH_KEYBOARD_LL, WH_MOUSE_LL, WM_HOTKEY, WM_KEYDOWN, WM_KEYUP,
    WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_MOUSEHWHEEL, WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_QUIT, WM_RBUTTONDOWN,
    WM_SYSKEYDOWN, WM_SYSKEYUP,
};

const VK_SHIFT: i32 = 0x10;
const VK_CONTROL: i32 = 0x11;
const VK_MENU: i32 = 0x12;
const VK_LWIN: i32 = 0x5B;
const VK_RWIN: i32 = 0x5C;
const VK_CAPITAL: u32 = 0x14;
const VK_ESCAPE: u32 = 0x1B;
const VK_RCONTROL: u32 = 0xA3;
const CHORD_ID: usize = 78; // the WM_HOTKEY id Windfall already handles
const QUICK_ID: usize = 79; // WM_HOTKEY id for a double tap of Right Ctrl
const TAP_MS: u64 = 300; // longest press that still counts as a tap
const DOUBLE_MS: u64 = 450; // longest gap between the two taps

static WINDOW: AtomicIsize = AtomicIsize::new(0); // where the chord is posted
static TAG: AtomicUsize = AtomicUsize::new(0); // dwExtraInfo on Windfall's own input
static CHORD: AtomicBool = AtomicBool::new(false); // Shift + Caps Lock reserved
static CAPS_HELD: AtomicBool = AtomicBool::new(false);
static WATCH_MOUSE: AtomicBool = AtomicBool::new(false);
static UIA_FOCUS: AtomicBool = AtomicBool::new(false); // UIA may inject keys while focusing
static LAST_INPUT: AtomicU64 = AtomicU64::new(0); // GetTickCount64 of the last physical input
static KEYS: AtomicU32 = AtomicU32::new(0); // physical key presses other than Escape
static MOUSE: AtomicU32 = AtomicU32::new(0); // physical mouse moves, clicks and wheels
static ESCAPES: AtomicU32 = AtomicU32::new(0); // Escape pressed twice within a second
static LAST_ESC: AtomicU64 = AtomicU64::new(0);
static ESC_DOWN: AtomicBool = AtomicBool::new(false);
static QUICK: AtomicBool = AtomicBool::new(false); // watch for a Right Ctrl double tap
static RCTRL_DOWN: AtomicU64 = AtomicU64::new(0); // when Right Ctrl went down (0 = up)
static RCTRL_CLEAN: AtomicBool = AtomicBool::new(false); // no other key since it went down
static LAST_TAP: AtomicU64 = AtomicU64::new(0); // when the last clean Right Ctrl tap ended
static THREAD: Mutex<Option<(u32, std::thread::JoinHandle<()>)>> = Mutex::new(None);

fn now() -> u64 {
    unsafe { GetTickCount64() }
}

fn down(vk: i32) -> bool {
    unsafe { GetAsyncKeyState(vk) as u16 & 0x8000 != 0 }
}

unsafe extern "system" fn keyboard(code: i32, msg: WPARAM, data: LPARAM) -> LRESULT {
    if code >= 0 {
        let k = &*(data as *const KBDLLHOOKSTRUCT);
        let msg = msg as u32;
        let pressing = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
        let releasing = msg == WM_KEYUP || msg == WM_SYSKEYUP;
        if CHORD.load(SeqCst) && k.vkCode == VK_CAPITAL {
            // Reserve Shift + Caps Lock without toggling Caps Lock.
            if releasing && CAPS_HELD.swap(false, SeqCst) {
                return 1;
            }
            if msg == WM_KEYDOWN {
                if CAPS_HELD.load(SeqCst) {
                    if down(VK_SHIFT) {
                        return 1;
                    }
                    // WM_KEYUP was lost across UAC/lock screen; clear stuck state.
                    CAPS_HELD.store(false, SeqCst);
                }
                if down(VK_SHIFT) && ![VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN].iter().any(|&vk| down(vk)) {
                    let hwnd = WINDOW.load(SeqCst);
                    if hwnd != 0 {
                        CAPS_HELD.store(true, SeqCst);
                        PostMessageW(hwnd as HWND, WM_HOTKEY, CHORD_ID, 0);
                        return 1;
                    }
                }
            }
        }
        if k.dwExtraInfo != TAG.load(SeqCst) && k.flags & LLKHF_INJECTED == 0 && QUICK.load(SeqCst) {
            quick_tap(k.vkCode, pressing, releasing);
        }
        if k.dwExtraInfo != TAG.load(SeqCst) {
            if pressing {
                let escape = k.vkCode == VK_ESCAPE;
                let from_focus = UIA_FOCUS.load(SeqCst) && k.flags & LLKHF_INJECTED != 0 && !escape;
                if !escape && !from_focus {
                    // Store timestamp BEFORE incrementing counter so readers never see a stale LAST_INPUT.
                    LAST_INPUT.store(now(), SeqCst);
                    KEYS.fetch_add(1, SeqCst);
                }
                if escape {
                    let t = now();
                    let prev = LAST_ESC.load(SeqCst);
                    // Expire stuck ESC_DOWN if WM_KEYUP was lost across UAC/lock screen.
                    if ESC_DOWN.load(SeqCst) && t.saturating_sub(prev) >= 1000 {
                        ESC_DOWN.store(false, SeqCst);
                    }
                    if !ESC_DOWN.swap(true, SeqCst) {
                        if t.saturating_sub(LAST_ESC.swap(t, SeqCst)) < 1000 {
                            ESCAPES.fetch_add(1, SeqCst);
                        }
                    }
                }
            } else if releasing && k.vkCode == VK_ESCAPE {
                ESC_DOWN.store(false, SeqCst);
            }
        }
    }
    CallNextHookEx(std::ptr::null_mut(), code, msg, data)
}

/// Two quick taps of Right Ctrl on their own post WM_HOTKEY(QUICK_ID).
/// Any other key in between, or a long press, cancels it, so Ctrl shortcuts
/// typed with Right Ctrl never trigger it. Physical keys only.
unsafe fn quick_tap(vk: u32, pressing: bool, releasing: bool) {
    if vk != VK_RCONTROL {
        if pressing {
            RCTRL_CLEAN.store(false, SeqCst);
            LAST_TAP.store(0, SeqCst);
        }
        return;
    }
    let t = now();
    if pressing {
        if RCTRL_DOWN.load(SeqCst) == 0 {
            RCTRL_DOWN.store(t, SeqCst);
            RCTRL_CLEAN.store(true, SeqCst);
        }
        return;
    }
    if !releasing {
        return;
    }
    let pressed = RCTRL_DOWN.swap(0, SeqCst);
    if pressed == 0 || !RCTRL_CLEAN.swap(false, SeqCst) || t.saturating_sub(pressed) > TAP_MS {
        LAST_TAP.store(0, SeqCst);
        return;
    }
    let last = LAST_TAP.swap(t, SeqCst);
    if last != 0 && t.saturating_sub(last) <= DOUBLE_MS {
        LAST_TAP.store(0, SeqCst);
        let hwnd = WINDOW.load(SeqCst);
        if hwnd != 0 {
            PostMessageW(hwnd as HWND, WM_HOTKEY, QUICK_ID, 0);
        }
    }
}

unsafe extern "system" fn mouse(code: i32, msg: WPARAM, data: LPARAM) -> LRESULT {
    if code >= 0 && WATCH_MOUSE.load(SeqCst) {
        let m = &*(data as *const MSLLHOOKSTRUCT);
        let msg = msg as u32;
        let counted = matches!(
            msg,
            WM_MOUSEMOVE | WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_MOUSEWHEEL | WM_MOUSEHWHEEL
        );
        if counted && m.dwExtraInfo != TAG.load(SeqCst) {
            LAST_INPUT.store(now(), SeqCst);
            MOUSE.fetch_add(1, SeqCst);
        }
    }
    CallNextHookEx(std::ptr::null_mut(), code, msg, data)
}

fn this_module() -> HINSTANCE {
    let mut module: HINSTANCE = std::ptr::null_mut();
    unsafe {
        GetModuleHandleExW(
            GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            keyboard as *const u16,
            &mut module,
        );
    }
    module
}

/// Start the hook thread. `window` receives WM_HOTKEY(78) for the chord;
/// `tag` marks Windfall's own SendInput events. Returns 1 when both hooks are
/// installed (or already running), 0 on failure.
#[no_mangle]
pub extern "C" fn wf_start(window: isize, tag: usize) -> i32 {
    // 0 means "keep the current window": the emergency stop starts the hooks
    // too, and must not take the shortcut away from Windfall's window.
    if window != 0 {
        WINDOW.store(window, SeqCst);
    }
    TAG.store(tag, SeqCst);
    let mut slot = THREAD.lock().unwrap_or_else(|e| e.into_inner());
    if let Some((_, handle)) = slot.as_ref() {
        if !handle.is_finished() {
            return 1;
        }
    }
    if let Some((_, handle)) = slot.take() {
        let _ = handle.join();
    }
    let (tx, rx) = std::sync::mpsc::channel();
    let handle = std::thread::spawn(move || unsafe {
        let mut msg: MSG = std::mem::zeroed();
        PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, PM_NOREMOVE); // create the queue
        let module = this_module();
        let kb = SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard), module, 0);
        let ms = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse), module, 0);
        let ok = !kb.is_null() && !ms.is_null();
        let _ = tx.send((GetCurrentThreadId(), ok));
        if ok {
            while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        if !kb.is_null() {
            UnhookWindowsHookEx(kb);
        }
        if !ms.is_null() {
            UnhookWindowsHookEx(ms);
        }
    });
    match rx.recv() {
        Ok((id, true)) => {
            *slot = Some((id, handle));
            1
        }
        _ => {
            let _ = handle.join();
            0
        }
    }
}

/// Remove both hooks and end the thread.
#[no_mangle]
pub extern "C" fn wf_stop() {
    let taken = THREAD.lock().unwrap_or_else(|e| e.into_inner()).take();
    if let Some((id, handle)) = taken {
        unsafe { PostThreadMessageW(id, WM_QUIT, 0, 0) };
        let _ = handle.join();
    }
}

/// Reserve (1) or release (0) Shift + Caps Lock.
#[no_mangle]
pub extern "C" fn wf_chord(on: i32) {
    CHORD.store(on != 0, SeqCst);
    if on == 0 {
        CAPS_HELD.store(false, SeqCst);
    }
}

/// Watch for a Right Ctrl double tap (1) or ignore it (0).
#[no_mangle]
pub extern "C" fn wf_quick(on: i32) {
    QUICK.store(on != 0, SeqCst);
    LAST_TAP.store(0, SeqCst);
    RCTRL_DOWN.store(0, SeqCst);
}

/// Count physical mouse input (1) or ignore it (0). Off outside tasks.
#[no_mangle]
pub extern "C" fn wf_watch_mouse(on: i32) {
    WATCH_MOUSE.store(on != 0, SeqCst);
}

/// Windfall is moving focus through UI Automation, which may inject keys.
#[no_mangle]
pub extern "C" fn wf_uia_focus(on: i32) {
    UIA_FOCUS.store(on != 0, SeqCst);
}

/// Milliseconds since the last physical key press or (watched) mouse input.
#[no_mangle]
pub extern "C" fn wf_idle_ms() -> u64 {
    now().saturating_sub(LAST_INPUT.load(SeqCst))
}

#[no_mangle]
pub extern "C" fn wf_keys() -> u32 {
    KEYS.load(SeqCst)
}

#[no_mangle]
pub extern "C" fn wf_mouse() -> u32 {
    MOUSE.load(SeqCst)
}

#[no_mangle]
pub extern "C" fn wf_escapes() -> u32 {
    ESCAPES.load(SeqCst)
}
